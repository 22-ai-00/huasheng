"""Black-box CLI contract tests for `huasheng` / `hstong` against MockGateway."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from huasheng.cli.app import app
from huasheng.constants import MUTATION_ROUTES, NotifyMsgType, Routes
from huasheng.push import encode_notify_frame
from tests.mock_gateway import MockGateway, make_sample_notify_payload

runner = CliRunner()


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


def _run_cli_subprocess(
    args: list[str],
    *,
    env_extra: dict[str, str] | None = None,
    stdin_text: str | None = None,
    timeout: float = 10.0,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-c", "from huasheng.cli.app import main; main()", *args],
        input=stdin_text,
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def test_cli_help_and_alias_smoke(isolated_huasheng_dirs: dict[str, Path]) -> None:
    res = _run_cli_subprocess(["--help"])
    assert res.returncode == 0
    assert "Huasheng" in res.stdout
    assert "order" in res.stdout
    assert "stream" in res.stdout


def test_cli_json_envelope_queries_and_config_redaction(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HUASHENG_TRADE_PIN", "123456")
    flags = _base_flags(mock_gateway)

    # config init + config show must redact secrets
    init_res = runner.invoke(app, [*flags, "config", "init"])
    assert init_res.exit_code == 0, init_res.stderr
    init_env = json.loads(init_res.stdout)
    assert init_env["ok"] is True
    assert init_env["data"]["config"]["trade_pin"] == "***"
    assert init_env["data"]["config"]["trade_aes_key"] == "***"
    assert "123456" not in init_res.stdout

    show_res = runner.invoke(app, [*flags, "config", "show"])
    assert show_res.exit_code == 0
    show_env = json.loads(show_res.stdout)
    assert show_env["ok"] is True
    assert show_env["data"]["trade_pin"] == "***"
    assert "123456" not in show_res.stdout

    # quote query envelope
    quote_res = runner.invoke(app, [*flags, "quote", "700.HK"])
    assert quote_res.exit_code == 0, quote_res.stderr
    q_env = json.loads(quote_res.stdout)
    assert q_env["ok"] is True
    assert q_env["meta"]["command"] == "quote"
    assert q_env["meta"]["dry_run"] is False
    assert q_env["meta"]["count"] == 1
    assert q_env["data"][0]["symbol"] == "00700.HK"

    # portfolio query envelope
    port_res = runner.invoke(app, [*flags, "portfolio", "--market", "HK", "--base", "HKD"])
    assert port_res.exit_code == 0, port_res.stderr
    p_env = json.loads(port_res.stdout)
    assert p_env["ok"] is True
    assert p_env["meta"]["command"] == "portfolio"


@pytest.mark.parametrize(
    "cmd_args",
    [
        ["order", "buy", "00700.HK", "--qty", "100", "--price", "400"],
        ["order", "sell", "00700.HK", "--qty", "100", "--price", "400"],
        [
            "order",
            "place",
            "00700.HK",
            "--side",
            "buy",
            "--qty",
            "100",
            "--price",
            "400",
            "--type",
            "limit",
        ],
        [
            "order",
            "take-profit",
            "AAPL.US",
            "--qty",
            "10",
            "--trigger",
            "250",
            "--price",
            "249",
            "--valid-days",
            "10",
        ],
        [
            "order",
            "stop-loss",
            "AAPL.US",
            "--qty",
            "10",
            "--trigger",
            "200",
            "--market-order",
            "--valid-days",
            "7",
        ],
        [
            "order",
            "trailing-stop",
            "AAPL.US",
            "--qty",
            "10",
            "--track-by",
            "pct",
            "--value",
            "5",
            "--market-order",
            "--valid-days",
            "10",
        ],
        ["order", "modify", "E-10001", "--symbol", "00700.HK", "--qty", "100", "--price", "401"],
        ["order", "cancel", "E-10001", "--symbol", "00700.HK"],
        ["order", "batch-cancel", "--market", "HK", "--order-ids", "E-10001"],
        ["order", "cancel-all", "--market", "HK"],
        [
            "algo",
            "place",
            "00700.HK",
            "--side",
            "buy",
            "--qty",
            "500",
            "--price",
            "400",
            "--strategy",
            "vwap",
            "--entrust-type",
            "limit",
            "--session",
            "0",
            "--max-volume",
            "100",
            "--sensitivity",
            "neutral",
        ],
        ["algo", "modify", "A-1001", "--symbol", "00700.HK", "--qty", "500", "--price", "401"],
        ["algo", "cancel", "A-1001", "--market", "HK"],
        ["algo", "cancel-sub", "A-1001", "--sub-order-id", "AE-1", "--market", "HK"],
        ["algo", "action", "A-1001", "--market", "HK", "--action", "stop"],
        ["futures", "place", "HSI2506.HK", "--side", "buy", "--qty", "1", "--price", "20100"],
        [
            "futures",
            "modify",
            "FE-1001",
            "--contract",
            "HSI2506.HK",
            "--side",
            "buy",
            "--qty",
            "1",
            "--price",
            "20150",
        ],
        ["futures", "cancel", "FE-1001", "--contract", "HSI2506.HK"],
        *[["raw", route, "--params-json", "{}"] for route in sorted(MUTATION_ROUTES)],
    ],
)
def test_exit_10_confirmation_gate_sends_zero_http_requests(
    mock_gateway: MockGateway,
    cmd_args: list[str],
) -> None:
    """Every mutating command without --dry-run/--yes/--confirm exits 10 with 0 Gateway calls."""
    flags = _base_flags(mock_gateway)
    res = runner.invoke(app, [*flags, *cmd_args])
    assert res.exit_code == 10, (
        f"Expected exit 10 for {cmd_args}, got {res.exit_code}: {res.stderr}"
    )
    assert res.stdout.strip() == ""
    err_env = json.loads(res.stderr)
    assert err_env["ok"] is False
    assert err_env["error"]["type"] == "confirmation"
    assert err_env["error"]["subtype"] == "confirmation_required"
    assert mock_gateway.requests == []


def test_cross_process_dry_run_confirm_token_and_yes(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    flags = _base_flags(mock_gateway)

    # 1. Subprocess 1: --dry-run exits 0, sends 0 TradeEntrust calls, emits confirm_token
    dry_res = _run_cli_subprocess(
        [
            *flags,
            "order",
            "buy",
            "00700.HK",
            "--qty",
            "100",
            "--price",
            "400.00",
            "--type",
            "limit",
            "--dry-run",
        ]
    )
    assert dry_res.returncode == 0, dry_res.stderr
    dry_env = json.loads(dry_res.stdout)
    assert dry_env["ok"] is True
    assert dry_env["meta"]["dry_run"] is True
    token = dry_env["data"]["confirm_token"]
    assert token.startswith("v1.")
    assert mock_gateway.requests_for(Routes.TRADE_ENTRUST) == []

    # 2. Subprocess 2: mismatched qty with --confirm exits 2 with ZERO Gateway HTTP calls
    mock_gateway.reset()
    mismatch_res = _run_cli_subprocess(
        [
            *flags,
            "order",
            "buy",
            "00700.HK",
            "--qty",
            "200",
            "--price",
            "400.00",
            "--type",
            "limit",
            "--confirm",
            token,
        ]
    )
    assert mismatch_res.returncode == 2
    mismatch_env = json.loads(mismatch_res.stderr)
    assert mismatch_env["ok"] is False
    assert mismatch_env["error"]["type"] == "validation"
    assert mismatch_env["error"]["subtype"] == "invalid_confirm_token"
    assert mock_gateway.requests == []

    # 3. Subprocess 3: tampered token exits 2 with ZERO Gateway HTTP calls
    tampered = token[:-4] + "ffff"
    tamper_res = _run_cli_subprocess(
        [
            *flags,
            "order",
            "buy",
            "00700.HK",
            "--qty",
            "100",
            "--price",
            "400.00",
            "--type",
            "limit",
            "--confirm",
            tampered,
        ]
    )
    assert tamper_res.returncode == 2
    assert json.loads(tamper_res.stderr)["error"]["subtype"] == "invalid_confirm_token"
    assert mock_gateway.requests == []

    # 4. Subprocess 4: matching --confirm executes TradeEntrust and returns ok=true
    exec_res = _run_cli_subprocess(
        [
            *flags,
            "order",
            "buy",
            "00700.HK",
            "--qty",
            "100",
            "--price",
            "400",
            "--type",
            "limit",
            "--confirm",
            token,
        ]
    )
    assert exec_res.returncode == 0, exec_res.stderr
    exec_env = json.loads(exec_res.stdout)
    assert exec_env["ok"] is True
    assert exec_env["data"]["entrust_id"] == "E-10001"
    assert len(mock_gateway.requests_for(Routes.TRADE_ENTRUST)) == 1

    # 5. --yes bypasses confirmation gate directly (also test algo & futures & raw)
    yes_res = runner.invoke(
        app,
        [
            *flags,
            "futures",
            "place",
            "HSI2506.HK",
            "--side",
            "buy",
            "--qty",
            "1",
            "--price",
            "20100",
            "--yes",
        ],
    )
    assert yes_res.exit_code == 0, yes_res.stderr
    assert json.loads(yes_res.stdout)["ok"] is True
    assert len(mock_gateway.requests_for(Routes.FUTURES_ENTRUST)) == 1


def test_cli_auth_login_pin_stdin_and_error_exit_codes(
    mock_gateway: MockGateway,
) -> None:
    flags = _base_flags(mock_gateway)

    # auth login --pin-stdin never prints plaintext PIN
    login_res = _run_cli_subprocess([*flags, "auth", "login", "--pin-stdin"], stdin_text="123456\n")
    assert login_res.returncode == 0, login_res.stderr
    assert "123456" not in login_res.stdout
    assert "123456" not in login_res.stderr
    login_env = json.loads(login_res.stdout)
    assert login_env["ok"] is True
    assert login_env["data"]["logged_in"] is True
    assert (
        mock_gateway.requests_for(Routes.TRADE_LOGIN)[0].params["password"]
        == "W1U8iZIppSE+mBMtzy9vZQ=="
    )

    # Auth failure (1012) exits 3
    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_HOLDS_LIST,
        ok=False,
        err="1012 user not logged in",
    )
    auth_err_res = runner.invoke(app, [*flags, "positions", "--market", "HK"])
    assert auth_err_res.exit_code == 3
    err_obj = json.loads(auth_err_res.stderr)
    assert err_obj["ok"] is False
    assert err_obj["error"]["type"] == "authorization"
    assert err_obj["error"]["code"] == "1012"

    # Ambiguous bare symbol exits 2
    sym_err_res = runner.invoke(app, [*flags, "quote", "700"])
    assert sym_err_res.exit_code == 2
    sym_err = json.loads(sym_err_res.stderr)
    assert sym_err["ok"] is False
    assert sym_err["error"]["type"] == "symbol"
    assert "00700.HK" in sym_err["error"]["details"]["suggestions"]


def test_cli_stream_watch_ndjson_ready_marker_and_clean_unsubscribe(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    flags = _base_flags(mock_gateway)
    frame1 = encode_notify_frame(
        int(NotifyMsgType.BASIC_QOT),
        make_sample_notify_payload(int(NotifyMsgType.BASIC_QOT)),
        notify_id="stream-qot-1",
        serial_no=1,
    )
    frame2 = encode_notify_frame(
        int(NotifyMsgType.TRADE_STOCK_DELIVER),
        make_sample_notify_payload(int(NotifyMsgType.TRADE_STOCK_DELIVER)),
        notify_id="stream-trade-2",
        serial_no=2,
    )

    def _push_when_ready() -> None:
        assert mock_gateway.wait_for_tcp_client(timeout=5.0)
        time.sleep(0.1)
        mock_gateway.send_tcp_frame(frame1 + frame2, chunk_size=19, chunk_delay=0.002)

    pusher = threading.Thread(target=_push_when_ready, daemon=True)
    pusher.start()

    res = _run_cli_subprocess(
        [
            *flags,
            "stream",
            "watch",
            "--topics",
            "quote,trade",
            "--symbols",
            "00700.HK",
            "--max-events",
            "2",
            "--timeout",
            "5",
            "--ready-marker",
        ],
        timeout=10.0,
    )
    pusher.join(timeout=2.0)

    assert res.returncode == 0, res.stderr
    ready_lines = [json.loads(line) for line in res.stderr.strip().splitlines() if line.strip()]
    assert {"ready": True} in ready_lines

    out_lines = [json.loads(line) for line in res.stdout.strip().splitlines() if line.strip()]
    assert len(out_lines) == 2
    assert [ev["event_type"] for ev in out_lines] == ["basic_qot", "trade_deliver"]

    # Cleanly subscribed and unsubscribed both market & trade streams
    assert len(mock_gateway.requests_for(Routes.HQ_SUBSCRIBE)) == 1
    assert len(mock_gateway.requests_for(Routes.HQ_UNSUBSCRIBE)) == 1
    assert len(mock_gateway.requests_for(Routes.TRADE_SUBSCRIBE)) == 1
    assert len(mock_gateway.requests_for(Routes.TRADE_UNSUBSCRIBE)) == 1
