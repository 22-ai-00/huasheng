"""Unit & CLI tests for graceful degradation, channel diagnostics, and hardening."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from huasheng import GatewayError, HuashengClient, HuashengConfig, UpstreamError
from huasheng.cli.diagnostics import read_tail_lines
from huasheng.cli.gateway_cmd import sanitize_log_line
from huasheng.constants import DataType, Routes
from huasheng.transport import map_upstream_error
from tests.conftest import build_clean_env
from tests.mock_gateway import MockGateway, MockHttpBehavior


def _run_cli(
    args: list[str],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from huasheng.cli.app import main; main()", *args],
        env=env or build_clean_env(),
        text=True,
        capture_output=True,
        timeout=15.0,
        check=False,
    )


def _base_flags(mock_gateway: MockGateway) -> list[str]:
    return [
        "--format",
        "json",
        "--host",
        mock_gateway.host,
        "--port",
        str(mock_gateway.http_port),
        "--tcp-port",
        str(mock_gateway.tcp_port),
    ]


def _get_unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _write_warning_log(config_dir: Path, content: str) -> Path:
    log_dir = config_dir / "gateway" / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "HSOpenAPIGateway.test.log.WARNING.20261221.log"
    log_file.write_text(content, encoding="utf-8")
    symlink = log_dir / "UNKNOWN.WARNING"
    if symlink.exists() or symlink.is_symlink():
        symlink.unlink()
    symlink.symlink_to(log_file.name)
    return log_file


def _mock_quote(
    code: str,
    data_type: int,
    *,
    last_price: float,
    last_close: float = 100.0,
) -> dict[str, Any]:
    return {
        "security": {"dataType": data_type, "code": code},
        "isSuspended": False,
        "openPrice": last_close,
        "highPrice": max(last_price, last_close),
        "lowPrice": min(last_price, last_close) if last_price > 0 else 0.0,
        "lastPrice": last_price,
        "lastClosePrice": last_close,
        "volume": 1000,
        "turnover": 100000.0,
        "secStatus": 0,
        "lotSize": 100,
    }


def test_map_upstream_error_channel_disconnected_and_auth_precedence() -> None:
    for msg in (
        "网络连接断开（WaitForInit）",
        "网络连接断开（Closed）",
        "10009:login overtime or invalid",
        "1018 gateway reconnecting",
    ):
        err = map_upstream_error(msg, route=Routes.HQ_SUBSCRIBE)
        assert isinstance(err, UpstreamError)
        assert err.subtype == "channel_disconnected"
        assert err.details["channel"] == "market_data"
        assert err.hint is not None and "doctor" in err.hint

    trade_err = map_upstream_error("1004 socket not init", route=Routes.TRADE_QUERY_HOLDS_LIST)
    assert isinstance(trade_err, UpstreamError)
    assert trade_err.subtype == "channel_disconnected"
    assert trade_err.details["channel"] == "trade"

    auth_err = map_upstream_error("1012 user not logged in", route=Routes.HQ_SUBSCRIBE)
    assert auth_err.error_type == "authorization"
    assert auth_err.subtype == "not_logged_in"

    cn_auth_err = map_upstream_error(
        "交易相关接口都必须交易登录成功后才可以调用",
        route=Routes.TRADE_QUERY_MARGIN_FUND_INFO,
    )
    assert cn_auth_err.error_type == "authorization"
    assert cn_auth_err.subtype == "not_logged_in"


def test_portfolio_full_quote_outage_falls_back_to_position_prices(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    mock_gateway.set_route_data(
        Routes.HS_QUERY_RATE_LIST,
        {"hkdRate": "1.0", "usdRate": "7.8", "cnyRate": "1.08"},
    )
    mock_gateway.set_route_handler(
        Routes.TRADE_QUERY_MARGIN_FUND_INFO,
        lambda req: (
            {"enableBalance": "1000.00", "frozenBalance": "0.00", "currency": "HKD"}
            if req.params.get("exchangeType") == "K"
            else {"enableBalance": "500.00", "frozenBalance": "0.00", "currency": "USD"}
        ),
    )
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        {
            "holdsList": [
                {
                    "stockCode": "01810.HK",
                    "stockName": "XIAOMI",
                    "exchangeType": "K",
                    "currentAmount": "200",
                    "enableAmount": "200",
                    "costPrice": "20.00",
                    "lastPrice": "25.00",
                    "marketValue": "5000.00",
                },
                {
                    "stockCode": "NVDA",
                    "stockName": "NVIDIA",
                    "exchangeType": "P",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "100.00",
                    "lastPrice": "120.00",
                    "marketValue": "1200.00",
                },
            ]
        },
    )
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_handler(
        Routes.HQ_BASIC_QOT,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（Closed）"),
    )

    with HuashengClient(gateway_config) as client:
        summary = client.portfolio_service.portfolio_summary(
            markets=["HK", "US"],
            base_currency="USD",
        )

    assert summary.quote_channel_ok is False
    assert summary.degraded is True
    assert len(summary.positions) == 2
    by_sym = {p.symbol: p for p in summary.positions}

    hk = by_sym["01810.HK"]
    assert hk.price_source == "position_fallback"
    assert hk.live_price == 25.0
    assert hk.market_value == 5000.0
    assert hk.unrealized_pnl == 1000.0
    assert hk.unrealized_pnl_pct == 25.0

    us = by_sym["NVDA.US"]
    assert us.price_source == "position_fallback"
    assert us.live_price == 120.0
    assert us.market_value == 1200.0
    assert us.unrealized_pnl == 200.0
    assert us.unrealized_pnl_pct == 20.0

    hkd_to_usd = round(1.0 / 7.8, 6)
    expected_cash = round(1000.0 * hkd_to_usd, 4) + 500.0
    expected_mv = round(5000.0 * hkd_to_usd, 4) + 1200.0
    assert summary.total_cash == pytest.approx(expected_cash, rel=1e-4)
    assert summary.total_market_value == pytest.approx(expected_mv, rel=1e-4)
    assert summary.total_equity == pytest.approx(expected_cash + expected_mv, rel=1e-4)
    assert any("position_fallback" in w for w in summary.warnings)


def test_portfolio_position_fallback_derives_price_from_market_value(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        {
            "holdsList": [
                {
                    "stockCode": "00700.HK",
                    "stockName": "TENCENT",
                    "exchangeType": "K",
                    "currentAmount": "100",
                    "enableAmount": "100",
                    "costPrice": "380.00",
                    "lastPrice": "0",
                    "marketValue": "42000.00",
                }
            ]
        },
    )
    mock_gateway.set_route_handler(
        Routes.HQ_BASIC_QOT,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )

    with HuashengClient(gateway_config) as client:
        summary = client.portfolio_service.portfolio_summary(markets=["HK"], base_currency="HKD")

    pos = summary.positions[0]
    assert summary.quote_channel_ok is False
    assert summary.degraded is True
    assert pos.price_source == "position_fallback"
    assert pos.live_price == 420.0
    assert pos.market_value == 42000.0
    assert pos.unrealized_pnl == 4000.0


def test_portfolio_mixed_per_symbol_pricing_cascade(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        {
            "holdsList": [
                {
                    "stockCode": "00700.HK",
                    "exchangeType": "K",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "300.00",
                    "lastPrice": "200.00",
                    "marketValue": "2000.00",
                },
                {
                    "stockCode": "01810.HK",
                    "exchangeType": "K",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "20.00",
                    "lastPrice": "24.00",
                    "marketValue": "240.00",
                },
                {
                    "stockCode": "09988.HK",
                    "exchangeType": "K",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "80.00",
                    "lastPrice": "",
                    "marketValue": "",
                },
                {
                    "stockCode": "09868.HK",
                    "exchangeType": "K",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "0",
                    "lastPrice": "0",
                    "marketValue": "0",
                },
            ]
        },
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {"basicQot": [_mock_quote("00700.HK", DataType.HK_STOCK, last_price=400.0)]},
    )

    with HuashengClient(gateway_config) as client:
        summary = client.portfolio_service.portfolio_summary(markets=["HK"], base_currency="HKD")

    assert summary.quote_channel_ok is True
    assert summary.degraded is True
    by_sym = {p.symbol: p for p in summary.positions}
    assert by_sym["00700.HK"].price_source == "live_quote"
    assert by_sym["00700.HK"].live_price == 400.0
    assert by_sym["01810.HK"].price_source == "position_fallback"
    assert by_sym["01810.HK"].live_price == 24.0
    assert by_sym["09988.HK"].price_source == "cost_fallback"
    assert by_sym["09988.HK"].live_price == 80.0
    assert by_sym["09868.HK"].price_source == "unavailable"
    assert by_sym["09868.HK"].live_price == 0.0
    assert len(summary.warnings) == 3


def test_portfolio_raises_connect_failed_when_gateway_unreachable(
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    closed_port = _get_unused_port()
    cfg = HuashengConfig(host="127.0.0.1", http_port=closed_port, timeout=0.5, read_retries=0)
    with HuashengClient(cfg) as client, pytest.raises(GatewayError) as exc_info:
        client.portfolio_service.portfolio_summary(markets=["HK"], base_currency="HKD")
    assert exc_info.value.code == "GATEWAY_UNREACHABLE"
    assert exc_info.value.subtype == "connect_failed"


def test_market_service_survives_subscribe_failure_and_raises_when_both_fail(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {"basicQot": [_mock_quote("00700.HK", DataType.HK_STOCK, last_price=405.0)]},
    )
    with HuashengClient(gateway_config) as client:
        items = client.market_service.quotes(["00700.HK"])
    assert len(items) == 1
    assert items[0].last_price == 405.0
    assert items[0].price_source == "live_quote"

    mock_gateway.set_route_data(Routes.HQ_BASIC_QOT, {"basicQot": []})
    with HuashengClient(gateway_config) as client, pytest.raises(UpstreamError) as exc_info:
        client.market_service.quotes(["00700.HK"])
    assert exc_info.value.subtype == "channel_disconnected"


def test_cli_quote_position_fallback_no_fallback_unheld_and_connect_refused(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        {
            "holdsList": [
                {
                    "stockCode": "00700.HK",
                    "exchangeType": "K",
                    "currentAmount": "100",
                    "enableAmount": "100",
                    "costPrice": "380.00",
                    "lastPrice": "412.50",
                    "marketValue": "41250.00",
                }
            ]
        },
    )
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_handler(
        Routes.HQ_BASIC_QOT,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（Closed）"),
    )
    flags = _base_flags(mock_gateway)

    res = _run_cli([*flags, "quote", "00700.HK", "AAPL.US"])
    assert res.returncode == 0, res.stderr
    env = json.loads(res.stdout)
    assert env["ok"] is True
    assert len(env["data"]) == 1
    assert env["data"][0]["symbol"] == "00700.HK"
    assert env["data"][0]["last_price"] == 412.5
    assert env["data"][0]["price_source"] == "position_fallback"
    assert env["meta"]["degraded"] is True
    assert any("position_fallback" in w for w in env["meta"]["warnings"])
    assert any("AAPL.US" in w for w in env["meta"]["warnings"])

    no_fb = _run_cli([*flags, "quote", "00700.HK", "--no-position-fallback"])
    assert no_fb.returncode == 1
    assert json.loads(no_fb.stderr)["error"]["subtype"] == "channel_disconnected"

    unheld = _run_cli([*flags, "quote", "MSFT.US"])
    assert unheld.returncode == 1
    assert json.loads(unheld.stderr)["error"]["subtype"] == "channel_disconnected"

    closed_port = _get_unused_port()
    refused = _run_cli(
        [
            "--format",
            "json",
            "--host",
            "127.0.0.1",
            "--port",
            str(closed_port),
            "--timeout",
            "0.5",
            "quote",
            "00700.HK",
        ]
    )
    assert refused.returncode == 1
    err_obj = json.loads(refused.stderr)["error"]
    assert err_obj["code"] == "GATEWAY_UNREACHABLE"
    assert err_obj["subtype"] == "connect_failed"
    assert "gateway status" in err_obj["hint"]
    assert "doctor" in err_obj["hint"]


def test_doctor_and_gateway_status_channel_separation(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    cfg_dir = isolated_huasheng_dirs["config_dir"]
    flags = _base_flags(mock_gateway)

    # Case A: Trade OK + pull OK + no warning log -> ready
    doc_a = json.loads(_run_cli([*flags, "doctor"]).stdout)["data"]
    assert doc_a["stage"] == "ready"
    assert doc_a["ready"] is True
    assert doc_a["trade_ready"] is True
    assert doc_a["market_data_ready"] is True
    st_a = json.loads(_run_cli([*flags, "gateway", "status"]).stdout)["data"]
    assert st_a["overall_status"] == "ready"
    assert st_a["trade_channel_ok"] is True
    assert st_a["market_data_ok"] is True

    # Case B: Trade OK + pull WaitForInit -> degraded
    mock_gateway.set_route_handler(
        Routes.HQ_US_OVERNIGHT_TRADE_CODES,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    doc_b = json.loads(_run_cli([*flags, "doctor"]).stdout)["data"]
    assert doc_b["stage"] == "degraded"
    assert doc_b["ready"] is False
    assert doc_b["trade_ready"] is True
    assert doc_b["market_data_ready"] is False
    assert doc_b["next_step"]["id"] == "market_data_degraded"
    st_b = json.loads(_run_cli([*flags, "gateway", "status"]).stdout)["data"]
    assert st_b["overall_status"] == "degraded"
    assert st_b["market_data_pull_ok"] is False

    # Case B+log: pull failure enriched with current-session quote_push 10009
    _write_warning_log(
        cfg_dir,
        "W20261221 13:51:40.272177 1 HSCore.cpp:204] core_init version=2.4.1\n"
        "E20261221 13:51:41.821254 1 HSQuantProxyGlClient.cpp:370] "
        "SendInit::cbk TCP行情推送GL数据源 119.28.183.126:28900 "
        "quantStatus=WaitForInit err=10009:login overtime or invalid\n",
    )
    doc_b2 = json.loads(_run_cli([*flags, "doctor"]).stdout)["data"]
    assert doc_b2["stage"] == "degraded"
    assert doc_b2["checks"]["market_data_push_ok"] is False
    assert "quote_push: 10009:login overtime or invalid" in doc_b2["checks"]["market_data_message"]

    # Case C: Trade OK + pull OK + current-session 10009 -> degraded
    mock_gateway.set_route_handler(
        Routes.HQ_US_OVERNIGHT_TRADE_CODES,
        lambda _req: MockHttpBehavior(ok=True, data={"securityCodes": ["AAPL"]}),
    )
    doc_c = json.loads(_run_cli([*flags, "doctor"]).stdout)["data"]
    assert doc_c["stage"] == "degraded"
    assert doc_c["checks"]["market_data_pull_ok"] is True
    assert doc_c["checks"]["market_data_push_ok"] is False
    assert doc_c["checks"]["market_data_reason"] == "quote_push_auth_invalid"
    st_c = json.loads(_run_cli([*flags, "gateway", "status"]).stdout)["data"]
    assert st_c["overall_status"] == "degraded"
    assert st_c["market_data_push_ok"] is False

    # Case D: Historical 10009 BEFORE a newer core_init + Inited -> ready (no false positive)
    _write_warning_log(
        cfg_dir,
        "W20261221 13:00:00.000000 1 HSCore.cpp:204] core_init version=2.4.1\n"
        "E20261221 13:00:01.000000 1 HSQuantProxyGlClient.cpp:370] "
        "SendInit::cbk TCP行情推送GL数据源 119.28.183.126:28900 "
        "err=10009:login overtime or invalid\n"
        "W20261221 14:00:00.000000 2 HSCore.cpp:204] core_init version=2.4.1\n"
        "W20261221 14:00:01.000000 2 HSQuantProxyGlClient.cpp:384] "
        "SendInit::cbk TCP行情推送GL数据源 18.166.128.200:28900 quantStatus=Inited\n",
    )
    doc_d = json.loads(_run_cli([*flags, "doctor"]).stdout)["data"]
    assert doc_d["stage"] == "ready"
    assert doc_d["checks"]["market_data_push_ok"] is True


def test_systemd_unit_hardening_and_gateway_config_tuning(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    systemd_dir = tmp_path / "systemd-user"
    env = build_clean_env({"HUASHENG_SYSTEMD_USER_DIR": str(systemd_dir)})
    dry = _run_cli(["--format", "json", "gateway", "service-install", "--dry-run"], env=env)
    assert dry.returncode == 0, dry.stderr
    content = json.loads(dry.stdout)["data"]["content"]
    unit_part, service_part = content.split("[Service]", 1)
    assert "StartLimitIntervalSec=300" in unit_part
    assert "StartLimitBurst=10" in unit_part
    assert "Restart=on-failure" in service_part
    assert "RestartSec=5" in service_part
    assert "TimeoutStopSec=15" in service_part
    assert "KillSignal=SIGTERM" in service_part

    res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--mobile",
            "13800000003",
            "--log-level",
            "WARNING",
            "--log-cleaner",
            "7",
            "--retry-connect-time",
            "1800",
        ]
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)["data"]
    assert data["log_level"] == "1"
    assert data["log_cleaner"] == "7"
    assert data["retry_connect_time"] == "1800"
    xml_path = Path(data["gateway_config_path"])
    root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert root.findtext("logLevel") == "1"
    assert root.findtext("logCleaner") == "7"
    assert root.findtext("retryConnectTime") == "1800"

    # --force without tuning flags preserves them
    keep = _run_cli(
        ["--format", "json", "setup", "gateway-config", "--force", "--country-code", "HKG"]
    )
    assert keep.returncode == 0, keep.stderr
    keep_root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert keep_root.findtext("logLevel") == "1"
    assert keep_root.findtext("logCleaner") == "7"
    assert keep_root.findtext("retryConnectTime") == "1800"

    for bad_args in (
        ["--log-level", "DEBUG"],
        ["--log-cleaner", "0"],
        ["--retry-connect-time", "10"],
    ):
        bad = _run_cli(["--format", "json", "setup", "gateway-config", "--force", *bad_args])
        assert bad.returncode == 2


def test_gateway_logs_fast_tail_and_extended_redaction(
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    cfg_dir = isolated_huasheng_dirs["config_dir"]
    log_dir = cfg_dir / "gateway" / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "HSOpenAPIGateway.big.log.INFO.20261221.log"
    filler = ("I1221 00:00:00 filler line " + ("x" * 100) + "\n") * 8500  # ~1.08 MB
    tail = (
        "I1221 12:00:01 mobile=13812345678 password=SecretPwd\n"
        "I1221 12:00:02 token=TokABC encryptedKey=EncXYZ==\n"
        "I1221 12:00:03 deviceNo=42-01-0A-8C-00-02 sid=Sid999 sign=SigHex\n"
        "I1221 12:00:04 <rememberPasswordCache>CacheBlob123</rememberPasswordCache>\n"
        "I1221 12:00:05 ready ok\n"
    )
    log_file.write_text(filler + tail, encoding="utf-8")
    (log_dir / "UNKNOWN.INFO").symlink_to(log_file.name)

    assert len(read_tail_lines(log_file, 5)) == 5
    assert sanitize_log_line('{"tradePin": "654321"}') == '{"tradePin": ***}'

    res = _run_cli(["--format", "json", "gateway", "logs", "-n", "5"])
    assert res.returncode == 0, res.stderr
    for secret in (
        "13812345678",
        "SecretPwd",
        "TokABC",
        "EncXYZ==",
        "42-01-0A-8C-00-02",
        "Sid999",
        "SigHex",
        "CacheBlob123",
    ):
        assert secret not in res.stdout
    lines = json.loads(res.stdout)["data"]["lines"]
    assert len(lines) == 5
    assert lines[-1] == "I1221 12:00:05 ready ok"
    assert "token=***" in lines[1]
    assert "encryptedKey=***" in lines[1]
    assert "<rememberPasswordCache>***</rememberPasswordCache>" in lines[3]


def test_market_service_quotes_batch_partial_subscribe_failure_and_edge_cases(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    # Partial BasicQot after Subscribe failure must preserve live items and surface error
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("NVDA", DataType.US_STOCK, last_price=145.0, last_close=140.0)
            ]
        },
    )
    with HuashengClient(gateway_config) as client:
        batch = client.market_service.quotes_batch(["NVDA.US", "ANT.US"])
        assert [item.symbol for item in batch.items] == ["NVDA.US"]
        assert batch.items[0].price_source == "live_quote"
        assert batch.items[0].last_price == 145.0
        assert batch.missing_symbols == ["ANT.US"]
        assert batch.has_channel_failure is True
        assert batch.degraded is True
        assert batch.primary_error is not None
        assert batch.primary_error.subtype == "channel_disconnected"

        with pytest.raises(UpstreamError) as exc_info:
            client.market_service.quotes(["NVDA.US", "ANT.US"])
        assert exc_info.value.subtype == "channel_disconnected"
        assert exc_info.value.details["missing_symbols"] == ["ANT.US"]
        assert exc_info.value.details["returned_symbols"] == ["NVDA.US"]
        assert exc_info.value.details["partial"] is True

        # Duplicate requested symbols with 1 returned item should not be treated as missing
        dup_batch = client.market_service.quotes_batch(["NVDA.US", "NVDA.US"])
        assert [item.symbol for item in dup_batch.items] == ["NVDA.US"]
        assert dup_batch.missing_symbols == []
        assert dup_batch.has_channel_failure is False
        assert dup_batch.degraded is False
        dup_items = client.market_service.quotes(["NVDA.US", "NVDA.US"])
        assert len(dup_items) == 1
        assert dup_items[0].symbol == "NVDA.US"

    # Subscribe failure + ALL requested symbols returned -> succeeds cleanly
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("NVDA", DataType.US_STOCK, last_price=145.0, last_close=140.0),
                _mock_quote("ANT", DataType.US_STOCK, last_price=152.0, last_close=150.0),
            ]
        },
    )
    with HuashengClient(gateway_config) as client:
        full_sub_err = client.market_service.quotes_batch(["NVDA.US", "ANT.US"])
        assert [item.symbol for item in full_sub_err.items] == ["NVDA.US", "ANT.US"]
        assert full_sub_err.missing_symbols == []
        assert full_sub_err.has_channel_failure is False
        assert full_sub_err.degraded is False
        assert len(client.market_service.quotes(["NVDA.US", "ANT.US"])) == 2

    # Subscribe failure + ZERO returned -> raises channel_disconnected
    mock_gateway.set_route_data(Routes.HQ_BASIC_QOT, {"basicQot": []})
    with HuashengClient(gateway_config) as client:
        empty_batch = client.market_service.quotes_batch(["NVDA.US", "ANT.US"])
        assert empty_batch.items == []
        assert empty_batch.missing_symbols == ["NVDA.US", "ANT.US"]
        assert empty_batch.has_channel_failure is True
        with pytest.raises(UpstreamError) as empty_exc:
            client.market_service.quotes(["NVDA.US", "ANT.US"])
        assert empty_exc.value.subtype == "channel_disconnected"
        assert empty_exc.value.details["missing_symbols"] == ["NVDA.US", "ANT.US"]

    # Normal full return (Subscribe OK + BasicQot full)
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=True, data={"result": 1}),
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("NVDA", DataType.US_STOCK, last_price=145.0, last_close=140.0),
                _mock_quote("ANT", DataType.US_STOCK, last_price=152.0, last_close=150.0),
            ]
        },
    )
    with HuashengClient(gateway_config) as client:
        ok_batch = client.market_service.quotes_batch(["NVDA.US", "ANT.US"])
        assert [item.symbol for item in ok_batch.items] == ["NVDA.US", "ANT.US"]
        assert ok_batch.missing_symbols == []
        assert ok_batch.has_channel_failure is False
        assert ok_batch.degraded is False
        assert all(item.price_source == "live_quote" for item in ok_batch.items)


def test_cli_quote_partial_subscribe_failure_held_unheld_zero_and_normal(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        {
            "holdsList": [
                {
                    "stockCode": "ANT",
                    "exchangeType": "P",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "140.00",
                    "lastPrice": "152.50",
                    "marketValue": "1525.00",
                }
            ]
        },
    )
    flags = _base_flags(mock_gateway)

    # (a) Subscribe fails + BasicQot returns only NVDA.US + missing ANT.US IS held
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("NVDA", DataType.US_STOCK, last_price=145.0, last_close=140.0)
            ]
        },
    )
    held_res = _run_cli([*flags, "quote", "NVDA.US", "ANT.US"])
    assert held_res.returncode == 0, held_res.stderr
    held_env = json.loads(held_res.stdout)
    assert held_env["ok"] is True
    assert held_env["meta"]["count"] == 2
    assert held_env["meta"]["degraded"] is True
    assert "missing_symbols" not in held_env["meta"]
    assert [row["symbol"] for row in held_env["data"]] == ["NVDA.US", "ANT.US"]
    assert held_env["data"][0]["price_source"] == "live_quote"
    assert held_env["data"][0]["last_price"] == 145.0
    assert held_env["data"][1]["price_source"] == "position_fallback"
    assert held_env["data"][1]["last_price"] == 152.5
    assert any("WaitForInit" in w for w in held_env["meta"]["warnings"])
    assert any("position_fallback" in w for w in held_env["meta"]["warnings"])

    # Reversed request order preserves requested ordering
    rev_res = _run_cli([*flags, "quote", "ANT.US", "NVDA.US"])
    assert rev_res.returncode == 0, rev_res.stderr
    rev_env = json.loads(rev_res.stdout)
    assert [row["symbol"] for row in rev_env["data"]] == ["ANT.US", "NVDA.US"]
    assert rev_env["data"][0]["price_source"] == "position_fallback"
    assert rev_env["data"][1]["price_source"] == "live_quote"

    # (b) Subscribe fails + BasicQot returns only NVDA.US + missing MSFT.US NOT held
    unheld_partial = _run_cli([*flags, "quote", "NVDA.US", "MSFT.US"])
    assert unheld_partial.returncode == 0, unheld_partial.stderr
    up_env = json.loads(unheld_partial.stdout)
    assert up_env["ok"] is True
    assert up_env["meta"]["count"] == 1
    assert up_env["data"][0]["symbol"] == "NVDA.US"
    assert up_env["data"][0]["price_source"] == "live_quote"
    assert up_env["meta"]["degraded"] is True
    assert up_env["meta"]["missing_symbols"] == ["MSFT.US"]
    assert any("WaitForInit" in w for w in up_env["meta"]["warnings"])
    assert any("MSFT.US" in w for w in up_env["meta"]["warnings"])

    no_fb_partial = _run_cli([*flags, "quote", "NVDA.US", "MSFT.US", "--no-position-fallback"])
    assert no_fb_partial.returncode == 1
    err_obj = json.loads(no_fb_partial.stderr)["error"]
    assert err_obj["subtype"] == "channel_disconnected"
    assert err_obj["details"]["missing_symbols"] == ["MSFT.US"]
    assert err_obj["details"]["returned_symbols"] == ["NVDA.US"]
    assert err_obj["details"]["partial"] is True

    # Mixed 3-symbol batch: held fallback + live + unheld missing
    mixed_res = _run_cli([*flags, "quote", "ANT.US", "NVDA.US", "MSFT.US"])
    assert mixed_res.returncode == 0, mixed_res.stderr
    mixed_env = json.loads(mixed_res.stdout)
    assert mixed_env["meta"]["count"] == 2
    assert [row["symbol"] for row in mixed_env["data"]] == ["ANT.US", "NVDA.US"]
    assert mixed_env["data"][0]["price_source"] == "position_fallback"
    assert mixed_env["data"][1]["price_source"] == "live_quote"
    assert mixed_env["meta"]["degraded"] is True
    assert mixed_env["meta"]["missing_symbols"] == ["MSFT.US"]
    assert any("WaitForInit" in w for w in mixed_env["meta"]["warnings"])
    assert any("position_fallback" in w for w in mixed_env["meta"]["warnings"])
    assert any("MSFT.US" in w for w in mixed_env["meta"]["warnings"])

    # (c) Subscribe fails + BasicQot returns empty list
    mock_gateway.set_route_data(Routes.HQ_BASIC_QOT, {"basicQot": []})
    zero_held = _run_cli([*flags, "quote", "ANT.US", "MSFT.US"])
    assert zero_held.returncode == 0, zero_held.stderr
    zh_env = json.loads(zero_held.stdout)
    assert zh_env["meta"]["count"] == 1
    assert zh_env["data"][0]["symbol"] == "ANT.US"
    assert zh_env["data"][0]["price_source"] == "position_fallback"
    assert zh_env["meta"]["degraded"] is True
    assert zh_env["meta"]["missing_symbols"] == ["MSFT.US"]
    assert any("WaitForInit" in w for w in zh_env["meta"]["warnings"])

    zero_unheld = _run_cli([*flags, "quote", "MSFT.US"])
    assert zero_unheld.returncode == 1
    assert json.loads(zero_unheld.stderr)["error"]["subtype"] == "channel_disconnected"

    zero_no_fb = _run_cli([*flags, "quote", "ANT.US", "--no-position-fallback"])
    assert zero_no_fb.returncode == 1
    assert json.loads(zero_no_fb.stderr)["error"]["subtype"] == "channel_disconnected"

    # (d) Normal full return -> no degraded, no warnings, no missing_symbols
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=True, data={"result": 1}),
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("NVDA", DataType.US_STOCK, last_price=145.0, last_close=140.0),
                _mock_quote("ANT", DataType.US_STOCK, last_price=152.0, last_close=150.0),
            ]
        },
    )
    ok_res = _run_cli([*flags, "quote", "NVDA.US", "ANT.US"])
    assert ok_res.returncode == 0, ok_res.stderr
    ok_env = json.loads(ok_res.stdout)
    assert ok_env["ok"] is True
    assert ok_env["meta"]["count"] == 2
    assert [row["symbol"] for row in ok_env["data"]] == ["NVDA.US", "ANT.US"]
    assert all(row["price_source"] == "live_quote" for row in ok_env["data"])
    assert "degraded" not in ok_env["meta"]
    assert "warnings" not in ok_env["meta"]
    assert "missing_symbols" not in ok_env["meta"]


def test_portfolio_partial_subscribe_failure_keeps_live_and_flags_channel_degraded(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        {
            "holdsList": [
                {
                    "stockCode": "NVDA",
                    "stockName": "NVIDIA",
                    "exchangeType": "P",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "120.00",
                    "lastPrice": "100.00",
                    "marketValue": "1000.00",
                },
                {
                    "stockCode": "ANT",
                    "stockName": "ANT",
                    "exchangeType": "P",
                    "currentAmount": "10",
                    "enableAmount": "10",
                    "costPrice": "140.00",
                    "lastPrice": "152.50",
                    "marketValue": "1525.00",
                },
            ]
        },
    )
    mock_gateway.set_route_handler(
        Routes.HQ_SUBSCRIBE,
        lambda _req: MockHttpBehavior(ok=False, err="网络连接断开（WaitForInit）"),
    )
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("NVDA", DataType.US_STOCK, last_price=145.0, last_close=140.0)
            ]
        },
    )

    with HuashengClient(gateway_config) as client:
        summary = client.portfolio_service.portfolio_summary(markets=["US"], base_currency="USD")

    assert summary.quote_channel_ok is False
    assert summary.degraded is True
    by_sym = {p.symbol: p for p in summary.positions}
    assert by_sym["NVDA.US"].price_source == "live_quote"
    assert by_sym["NVDA.US"].live_price == 145.0
    assert by_sym["ANT.US"].price_source == "position_fallback"
    assert by_sym["ANT.US"].live_price == 152.5
    assert any("WaitForInit" in w for w in summary.warnings)
    assert any("position_fallback" in w for w in summary.warnings)
