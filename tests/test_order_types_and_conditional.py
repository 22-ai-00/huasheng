"""Comprehensive offline tests for order-type matrix, conditional orders, and 2001 handling."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from huasheng import HuashengClient, HuashengConfig, ValidationError
from huasheng.cli.app import app
from huasheng.constants import (
    CondTrackType,
    DataType,
    EntrustType,
    Routes,
    SessionType,
    StatusCode,
)
from huasheng.errors import AuthError, UpstreamError
from huasheng.services.order_rules import (
    ORDER_TYPE_SPECS,
    list_order_types,
    normalize_cond_track_type,
    normalize_entrust_type,
    normalize_session_type,
    normalize_side,
)
from huasheng.transport import extract_error_code, map_upstream_error
from tests.mock_gateway import MockGateway

runner = CliRunner()


def _mock_quote(
    code: str,
    data_type: int,
    *,
    last_price: float,
    last_close: float | None = None,
    lot_size: int = 100,
) -> dict[str, Any]:
    close = last_price if last_close is None else last_close
    return {
        "security": {"dataType": data_type, "code": code},
        "isSuspended": False,
        "openPrice": close,
        "highPrice": max(last_price, close),
        "lowPrice": min(last_price, close) if last_price > 0 else 0.0,
        "lastPrice": last_price,
        "lastClosePrice": close,
        "volume": 100000,
        "turnover": 1000000.0,
        "secStatus": 0,
        "lotSize": lot_size,
    }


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


def _run_cli_subprocess(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from huasheng.cli.app import main; main()", *args],
        env=dict(os.environ),
        text=True,
        capture_output=True,
        timeout=15.0,
        check=False,
    )


# ---------------------------------------------------------------------------
# 1. Exact reproduction of 2026-12-22 SPCH.US 2001 incident
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("extra_args", [[], ["--cond-track", "3"]])
def test_spch_2026_12_22_incident_blocked_on_dry_run(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
    extra_args: list[str],
) -> None:
    """Exact SPCH.US buy + type 31 command must fail locally on --dry-run with 0 TradeEntrust."""
    flags = _base_flags(mock_gateway)
    res = runner.invoke(
        app,
        [
            *flags,
            "order",
            "place",
            "SPCH.US",
            "--side",
            "buy",
            "--qty",
            "100",
            "--price",
            "8.19",
            "--type",
            "31",
            "--session",
            "3",
            "--cond-value",
            "8.19",
            "--valid-days",
            "10",
            *extra_args,
            "--dry-run",
        ],
    )
    assert res.exit_code == 2
    assert res.stdout.strip() == ""
    err = json.loads(res.stderr)
    assert err["ok"] is False
    assert err["error"]["code"] == "INVALID_CONDITIONAL_SIDE"
    assert err["error"]["subtype"] == "conditional_buy_unsupported"
    assert "2001" in err["error"]["message"]
    assert "sell" in err["error"]["hint"]
    assert "short-close" in err["error"]["hint"]
    assert mock_gateway.requests_for(Routes.TRADE_ENTRUST) == []
    assert mock_gateway.requests == []


# ---------------------------------------------------------------------------
# 2. Constants & transport error mapping (IBuzzError 2001/2002/9999/112)
# ---------------------------------------------------------------------------


def test_transport_error_codes_and_business_param_hints() -> None:
    assert extract_error_code("2001:业务参数错误") == StatusCode.BIZ_PARAM_ERROR.value
    assert extract_error_code("2002:业务参数超过限制") == StatusCode.BIZ_PARAM_LIMIT_ERROR.value
    assert extract_error_code("9999:业务处理失败") == StatusCode.BIZ_PROCESS_FAIL.value
    assert extract_error_code("112:交易登录超时") == StatusCode.TRADE_LOGIN_OVERTIME.value
    assert extract_error_code("112 交易登录超时") == StatusCode.TRADE_LOGIN_OVERTIME.value
    # Must NOT false-match "112" inside port numbers like 11112
    assert extract_error_code("Cannot connect to 127.0.0.1:11112") is None
    assert extract_error_code("order 20010 failed") is None

    err_entrust = map_upstream_error("2001:业务参数错误", route=Routes.TRADE_ENTRUST)
    assert isinstance(err_entrust, ValidationError)
    assert err_entrust.exit_code == 2
    assert err_entrust.code == "2001"
    assert err_entrust.subtype == "business_param_error"
    assert err_entrust.hint is not None
    assert "condTrackType" in err_entrust.hint
    assert "validDays" in err_entrust.hint

    err_limit = map_upstream_error("2002:业务参数超过限制", route=Routes.TRADE_CHANGE_ENTRUST)
    assert isinstance(err_limit, ValidationError)
    assert err_limit.code == "2002"
    assert err_limit.subtype == "business_param_error"

    err_generic = map_upstream_error("2001:业务参数错误", route=Routes.HQ_BASIC_QOT)
    assert isinstance(err_generic, ValidationError)
    assert err_generic.code == "2001"
    assert err_generic.hint is not None
    assert "condTrackType" not in err_generic.hint

    err_112 = map_upstream_error("112:交易登录超时", route=Routes.TRADE_QUERY_HOLDS_LIST)
    assert isinstance(err_112, AuthError)
    assert err_112.exit_code == 3
    assert err_112.code == "112"

    err_9999 = map_upstream_error("9999:业务处理失败", route=Routes.TRADE_ENTRUST)
    assert isinstance(err_9999, UpstreamError)
    assert err_9999.code == "9999"


# ---------------------------------------------------------------------------
# 3. Order type specs, aliases, side/session/track normalization
# ---------------------------------------------------------------------------


def test_all_18_entrust_types_defined_and_aliased() -> None:
    expected_codes = {member.value for member in EntrustType}
    assert set(ORDER_TYPE_SPECS.keys()) == expected_codes
    assert len(expected_codes) == 18

    assert normalize_entrust_type("take-profit-limit") == "31"
    assert normalize_entrust_type("tp-limit") == "31"
    assert normalize_entrust_type("take-profit-market") == "32"
    assert normalize_entrust_type("stop-loss-limit") == "33"
    assert normalize_entrust_type("stop-limit") == "33"
    assert normalize_entrust_type("stop-loss-market") == "34"
    assert normalize_entrust_type("trailing-stop-limit") == "35"
    assert normalize_entrust_type("tsl-limit") == "35"
    assert normalize_entrust_type("trailing-stop-market") == "36"
    assert normalize_entrust_type("enhanced-limit") == "2"
    assert normalize_entrust_type("elo") == "2"
    assert normalize_entrust_type("auction-limit") == "0"
    assert normalize_entrust_type("dark-pool") == "6"
    assert normalize_entrust_type("odd-lot") == "7"
    assert normalize_entrust_type("iceberg-market") == "8"
    assert normalize_entrust_type("iceberg-limit") == "9"
    assert normalize_entrust_type("hidden-market") == "10"
    assert normalize_entrust_type("hidden-limit") == "11"


def test_side_mapping_matches_official_huasheng_docs() -> None:
    assert normalize_side("buy") == "1"
    assert normalize_side("long-open") == "1"
    assert normalize_side("sell") == "2"
    assert normalize_side("long-close") == "2"
    # Official Huasheng OpenAPI: '3' = 空头平仓, '4' = 空头开仓
    assert normalize_side("short-close") == "3"
    assert normalize_side("short-buy") == "3"
    assert normalize_side("buy-to-cover") == "3"
    assert normalize_side("cover") == "3"
    assert normalize_side("short-open") == "4"
    assert normalize_side("short-sell") == "4"
    assert normalize_side("sell-short") == "4"


def test_short_side_buying_power_checks_use_correct_fields(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    us_quote = {
        "basicQot": [
            _mock_quote("AAPL", DataType.US_STOCK, last_price=220.0, lot_size=0)
        ]
    }
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        # short-close (3) checks shortCloseAvailable
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
            data={"data": {"shortCloseAvailable": "5", "shortOpenAvailable": "500"}},
        )
        with pytest.raises(ValidationError) as exc_close:
            svc.validate_order(
                symbol="AAPL.US", side="short-close", quantity=10, price="220"
            )
        assert exc_close.value.code == "INSUFFICIENT_SHORT_CLOSE"

        # short-open (4) checks shortOpenAvailable
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
            data={"data": {"shortCloseAvailable": "500", "shortOpenAvailable": "5"}},
        )
        with pytest.raises(ValidationError) as exc_open:
            svc.validate_order(
                symbol="AAPL.US", side="short-open", quantity=10, price="220"
            )
        assert exc_open.value.code == "INSUFFICIENT_SHORT_POWER"


def test_session_and_cond_track_normalization() -> None:
    assert normalize_session_type("regular", is_conditional=False) == "0"
    assert normalize_session_type("extended", is_conditional=False) == "1"
    assert normalize_session_type("regular", is_conditional=True) == "3"
    assert normalize_session_type("dark", is_conditional=True) == "5"
    assert normalize_session_type("extended", is_conditional=True) == "7"

    with pytest.raises(ValidationError) as overnight_exc:
        normalize_session_type("overnight", is_conditional=False)
    assert overnight_exc.value.code == "OVERNIGHT_ORDER_UNSUPPORTED"

    with pytest.raises(ValidationError) as dark_reg_exc:
        normalize_session_type("dark", is_conditional=False)
    assert dark_reg_exc.value.code == "INVALID_SESSION_TYPE"

    with pytest.raises(ValidationError) as sess6_exc:
        normalize_session_type("6", is_conditional=True)
    assert sess6_exc.value.code == "INVALID_SESSION_TYPE"
    assert "6/8/9" in (sess6_exc.value.hint or "")

    assert normalize_cond_track_type("pct") == "1"
    assert normalize_cond_track_type("percentage") == "1"
    assert normalize_cond_track_type("spread") == "2"
    assert normalize_cond_track_type("diff") == "2"
    assert normalize_cond_track_type("3") == "3"


# ---------------------------------------------------------------------------
# 4. Market x order-type x session matrix validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "etype", "session", "price", "extra"),
    [
        ("00700.HK", "0", "0", "400", {}),
        ("00700.HK", "1", "0", "400", {}),
        ("00700.HK", "2", "0", "400", {}),
        ("00700.HK", "3", "0", "400", {}),
        ("00700.HK", "4", "0", "400", {}),
        ("00700.HK", "6", "0", "400", {}),
        ("00700.HK", "7", "0", "400", {}),
        ("AAPL.US", "3", "0", "220", {}),
        ("AAPL.US", "3", "1", "220", {}),
        ("AAPL.US", "5", "0", None, {}),
        ("AAPL.US", "8", "0", None, {"iceberg_display_size": 10}),
        ("AAPL.US", "9", "1", "220", {"iceberg_display_size": 10}),
        ("AAPL.US", "10", "0", None, {}),
        ("AAPL.US", "11", "1", "220", {}),
        ("AAPL261218C2200000.US", "3", "0", "5.5", {}),
        ("AAPL261218C2200000.US", "5", "0", None, {}),
        ("600519.SH", "3", "0", "1500", {}),
        ("000001.SZ", "3", "0", "12", {}),
    ],
)
def test_valid_regular_market_type_session_matrix(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    symbol: str,
    etype: str,
    session: str,
    price: str | None,
    extra: dict[str, Any],
) -> None:
    with HuashengClient(gateway_config) as client:
        res = client.trading_service.validate_order(
            symbol=symbol,
            side="buy",
            quantity=100,
            price=price,
            entrust_type=etype,
            session_type=session,
            check_quote=False,
            check_buying_power=False,
            **extra,
        )
    assert res.valid is True
    assert res.entrust_type == etype
    assert res.session_type == session
    if etype in ("8", "10"):
        assert any("Java SDK" in w for w in res.warnings)


@pytest.mark.parametrize(
    ("symbol", "etype", "session", "side", "expected_code"),
    [
        # HK rejects US-only regular & conditional market types
        ("00700.HK", "5", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("00700.HK", "9", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("00700.HK", "11", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("00700.HK", "32", "3", "sell", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("00700.HK", "34", "3", "sell", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("00700.HK", "36", "3", "sell", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        # HK rejects extended session 1 and US conditional session 7
        ("00700.HK", "3", "1", "buy", "UNSUPPORTED_SESSION_FOR_MARKET"),
        ("00700.HK", "31", "7", "sell", "UNSUPPORTED_SESSION_FOR_MARKET"),
        # US rejects HK-only order types
        ("AAPL.US", "0", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL.US", "1", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL.US", "2", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL.US", "4", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL.US", "6", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL.US", "7", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        # US rejects extended on market & HK dark session on conditional
        ("AAPL.US", "5", "1", "buy", "UNSUPPORTED_SESSION_FOR_MARKET"),
        ("AAPL.US", "31", "5", "sell", "UNSUPPORTED_SESSION_FOR_MARKET"),
        ("AAPL.US", "32", "7", "sell", "UNSUPPORTED_SESSION_FOR_MARKET"),
        ("AAPL.US", "34", "7", "sell", "UNSUPPORTED_SESSION_FOR_MARKET"),
        ("AAPL.US", "36", "7", "sell", "UNSUPPORTED_SESSION_FOR_MARKET"),
        # US options reject iceberg, hidden, conditional, and extended session
        ("AAPL261218C2200000.US", "9", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL261218C2200000.US", "11", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL261218C2200000.US", "31", "3", "sell", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("AAPL261218C2200000.US", "3", "1", "buy", "UNSUPPORTED_SESSION_FOR_MARKET"),
        # SH/SZ accept only limit (3), session 0, buy/sell
        ("600519.SH", "5", "0", "buy", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("600519.SH", "31", "3", "sell", "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"),
        ("600519.SH", "3", "1", "buy", "UNSUPPORTED_SESSION_FOR_MARKET"),
        ("600519.SH", "3", "0", "short-open", "INVALID_SIDE_FOR_MARKET"),
        ("000001.SZ", "3", "0", "short-close", "INVALID_SIDE_FOR_MARKET"),
    ],
)
def test_invalid_market_type_session_side_matrix_rejected(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    symbol: str,
    etype: str,
    session: str,
    side: str,
    expected_code: str,
) -> None:
    kwargs: dict[str, Any] = {}
    if etype in ("8", "9"):
        kwargs["iceberg_display_size"] = 10
    if etype in ("31", "32", "33", "34", "35", "36"):
        kwargs["cond_value"] = "10"
        kwargs["valid_days"] = 5
    if etype in ("35", "36"):
        kwargs["cond_track_type"] = "1"
    price = None if etype in ("5", "8", "10", "32", "34", "36") else "100"

    with HuashengClient(gateway_config) as client, pytest.raises(ValidationError) as exc:
        client.trading_service.validate_order(
            symbol=symbol,
            side=side,
            quantity=100,
            price=price,
            entrust_type=etype,
            session_type=session,
            check_quote=False,
            check_buying_power=False,
            **kwargs,
        )
    assert exc.value.code == expected_code


# ---------------------------------------------------------------------------
# 5. Iceberg & conditional static/live validation rules
# ---------------------------------------------------------------------------


def test_iceberg_display_size_validation(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service
        with pytest.raises(ValidationError) as miss_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="buy",
                quantity=100,
                price="220",
                entrust_type="iceberg-limit",
                check_quote=False,
                check_buying_power=False,
            )
        assert miss_exc.value.code == "MISSING_ICEBERG_SIZE"

        with pytest.raises(ValidationError) as gt_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="buy",
                quantity=100,
                price="220",
                entrust_type="iceberg-limit",
                iceberg_display_size=101,
                check_quote=False,
                check_buying_power=False,
            )
        assert gt_exc.value.code == "INVALID_ICEBERG_SIZE"

        with pytest.raises(ValidationError) as unexp_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="buy",
                quantity=100,
                price="220",
                entrust_type="limit",
                iceberg_display_size=10,
                check_quote=False,
                check_buying_power=False,
            )
        assert unexp_exc.value.code == "UNEXPECTED_ICEBERG_SIZE"


def test_conditional_static_constraints_and_boundaries(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        # Regular order rejects conditional params
        with pytest.raises(ValidationError) as reg_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="buy",
                quantity=10,
                price="220",
                entrust_type="limit",
                valid_days=5,
                check_quote=False,
                check_buying_power=False,
            )
        assert reg_exc.value.code == "CONDITIONAL_PARAM_ON_REGULAR_ORDER"

        # Conditional short-open rejected
        with pytest.raises(ValidationError) as so_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="short-open",
                quantity=10,
                price="220",
                entrust_type="33",
                cond_value="210",
                valid_days=5,
                check_quote=False,
                check_buying_power=False,
            )
        assert so_exc.value.code == "INVALID_CONDITIONAL_SIDE"

        # validDays required, 0/101 rejected, 100 accepted
        with pytest.raises(ValidationError) as miss_vd:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                price="249",
                entrust_type="31",
                cond_value="250",
                check_quote=False,
                check_buying_power=False,
            )
        assert miss_vd.value.code == "MISSING_VALID_DAYS"

        with pytest.raises(ValidationError) as over_vd:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                price="249",
                entrust_type="31",
                cond_value="250",
                valid_days=101,
                check_quote=False,
                check_buying_power=False,
            )
        assert over_vd.value.code == "INVALID_VALID_DAYS"

        ok_100 = svc.validate_order(
            symbol="AAPL.US",
            side="sell",
            quantity=10,
            price="249",
            entrust_type="31",
            cond_value="250",
            valid_days=100,
            check_quote=False,
            check_buying_power=False,
        )
        assert ok_100.valid_days == 100

        # Non-trailing 31-34 reject condTrackType (1, 2, or 3)
        for bad_track in ("1", "2", "3"):
            with pytest.raises(ValidationError) as track_exc:
                svc.validate_order(
                    symbol="AAPL.US",
                    side="sell",
                    quantity=10,
                    price="249",
                    entrust_type="33",
                    cond_value="200",
                    cond_track_type=bad_track,
                    valid_days=5,
                    check_quote=False,
                    check_buying_power=False,
                )
            assert track_exc.value.code == "UNEXPECTED_COND_TRACK_TYPE"

        # Trailing 35/36 require condTrackType 1 or 2, reject 3, pct in (0, 100)
        with pytest.raises(ValidationError) as miss_tr:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                entrust_type="36",
                cond_value="5",
                valid_days=5,
                check_quote=False,
                check_buying_power=False,
            )
        assert miss_tr.value.code == "MISSING_COND_TRACK_TYPE"

        with pytest.raises(ValidationError) as tr3:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                entrust_type="36",
                cond_value="5",
                cond_track_type=CondTrackType.FIX_PRICE,
                valid_days=5,
                check_quote=False,
                check_buying_power=False,
            )
        assert tr3.value.code == "INVALID_COND_TRACK_TYPE"

        with pytest.raises(ValidationError) as pct_bad:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                entrust_type="36",
                cond_value="100",
                cond_track_type="pct",
                valid_days=5,
                check_quote=False,
                check_buying_power=False,
            )
        assert pct_bad.value.code == "INVALID_COND_VALUE"

        # Conditional market orders reject non-zero limit price
        with pytest.raises(ValidationError) as mkt_p:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                price="200",
                entrust_type="34",
                cond_value="205",
                valid_days=5,
                check_quote=False,
                check_buying_power=False,
            )
        assert mkt_p.value.code == "PRICE_NOT_ALLOWED_FOR_MARKET_ORDER"


@pytest.mark.parametrize(
    ("etype", "side", "trigger", "price", "should_pass"),
    [
        # Take-profit (31/32): sell > last(220); short-close < last(220)
        ("31", "sell", "250", "249", True),
        ("31", "sell", "220", "219", False),
        ("31", "sell", "210", "209", False),
        ("31", "short-close", "190", "191", True),
        ("31", "short-close", "220", "221", False),
        ("32", "sell", "250", None, True),
        ("32", "sell", "200", None, False),
        # Stop-loss (33/34): sell < last(220); short-close > last(220)
        ("33", "sell", "200", "199", True),
        ("33", "sell", "220", "219", False),
        ("33", "sell", "250", "249", False),
        ("33", "short-close", "240", "241", True),
        ("33", "short-close", "200", "201", False),
        ("34", "sell", "200", None, True),
        ("34", "sell", "230", None, False),
    ],
)
def test_conditional_trigger_direction_vs_live_quote(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    etype: str,
    side: str,
    trigger: str,
    price: str | None,
    should_pass: bool,
) -> None:
    mock_gateway.enqueue_response(
        Routes.HQ_BASIC_QOT,
        data={
            "basicQot": [
                _mock_quote("AAPL", DataType.US_STOCK, last_price=220.0, lot_size=0)
            ]
        },
    )
    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
        data={
            "data": {
                "longOpenAvailable": "100",
                "longCloseAvailable": "100",
                "shortCloseAvailable": "100",
            }
        },
    )
    with HuashengClient(gateway_config) as client:
        if should_pass:
            res = client.trading_service.validate_order(
                symbol="AAPL.US",
                side=side,
                quantity=10,
                price=price,
                entrust_type=etype,
                cond_value=trigger,
                valid_days=5,
            )
            assert res.valid is True
            # Verify max-available asset query uses underlying 3/5 instead of 31-36
            asset_req = mock_gateway.requests_for(Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET)[-1]
            expected_asset_type = "5" if etype in ("32", "34") else "3"
            assert asset_req.params["entrustType"] == expected_asset_type
        else:
            with pytest.raises(ValidationError) as exc:
                client.trading_service.validate_order(
                    symbol="AAPL.US",
                    side=side,
                    quantity=10,
                    price=price,
                    entrust_type=etype,
                    cond_value=trigger,
                    valid_days=5,
                )
            assert exc.value.code == "INVALID_TRIGGER_PRICE"
            assert exc.value.subtype == "invalid_trigger_direction"


def test_conditional_limit_vs_trigger_deviation_and_warnings(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    us_quote = {
        "basicQot": [_mock_quote("AAPL", DataType.US_STOCK, last_price=220.0, lot_size=0)]
    }
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        # Trailing spread >= last_price rejected
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        with pytest.raises(ValidationError) as sp_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                entrust_type="36",
                cond_track_type="spread",
                cond_value="220",
                valid_days=5,
                check_buying_power=False,
            )
        assert sp_exc.value.code == "INVALID_COND_VALUE"

        # Fat-finger limit vs trigger deviation (>10%) blocked unless allow_price_deviation
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        with pytest.raises(ValidationError) as dev_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="sell",
                quantity=10,
                price="170",
                entrust_type="33",
                cond_value="200",
                valid_days=5,
                check_buying_power=False,
            )
        assert dev_exc.value.code == "PRICE_DEVIATION"

        # Non-blocking fillability warning when stop-loss sell limit > trigger
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        warn_res = svc.validate_order(
            symbol="AAPL.US",
            side="sell",
            quantity=10,
            price="205",
            entrust_type="33",
            cond_value="200",
            valid_days=5,
            check_buying_power=False,
        )
        assert warn_res.valid is True
        assert any("may not fill immediately" in w for w in warn_res.warnings)

        # Conditional sell order uses short-close fallback asset_price when last_price <= 0
        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={"basicQot": [_mock_quote("AAPL", DataType.US_STOCK, last_price=0.0, lot_size=0)]},
        )
        zero_res = svc.validate_order(
            symbol="AAPL.US",
            side="sell",
            quantity=10,
            entrust_type="34",
            cond_value="200",
            valid_days=5,
        )
        assert zero_res.valid is True
        assert any("skipped conditional trigger direction check" in w for w in zero_res.warnings)
        asset_req = mock_gateway.requests_for(Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET)[-1]
        assert asset_req.params["entrustPrice"] == "200"
        assert asset_req.params["entrustType"] == "5"


# ---------------------------------------------------------------------------
# 6. Conditional modify, cancel & reconcile_orders filtering
# ---------------------------------------------------------------------------


def test_conditional_modify_validation_and_reconcile_filtering(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        # Modifying with cond_value but missing entrust_type fails
        with pytest.raises(ValidationError) as miss_et:
            svc.modify_order("C-1001", "AAPL.US", 10, price="249", cond_value="250")
        assert miss_et.value.code == "MISSING_ENTRUST_TYPE"

        # Missing cond_value on conditional modify fails
        with pytest.raises(ValidationError) as miss_cv:
            svc.modify_order("C-1001", "AAPL.US", 10, price="249", entrust_type="stop-loss-limit")
        assert miss_cv.value.code == "MISSING_COND_VALUE"

        # valid_days > 100 on conditional modify fails
        with pytest.raises(ValidationError) as bad_vd:
            svc.modify_order(
                "C-1001",
                "AAPL.US",
                10,
                price="199",
                entrust_type="33",
                cond_value="200",
                valid_days=101,
            )
        assert bad_vd.value.code == "INVALID_VALID_DAYS"

        # Trailing stop modify requires cond_track_type 1/2
        with pytest.raises(ValidationError) as tr_miss:
            svc.modify_order(
                "C-1001",
                "AAPL.US",
                10,
                entrust_type="trailing-stop-market",
                cond_value="4",
            )
        assert tr_miss.value.code == "MISSING_COND_TRACK_TYPE"

        # Valid conditional modify sends normalized wire fields
        res = svc.modify_order(
            "C-1001",
            "AAPL.US",
            10,
            entrust_type="trailing-stop-market",
            cond_track_type="pct",
            cond_value="4",
            valid_days=10,
            session_type=SessionType.COND_ORDER_DEFAULT,
        )
        assert res.entrust_id == "E-10001"  # type: ignore[union-attr]
        mod_req = mock_gateway.requests_for(Routes.TRADE_CHANGE_ENTRUST)[-1]
        assert mod_req.params["entrustType"] == "36"
        assert mod_req.params["condTrackType"] == "1"
        assert mod_req.params["condValue"] == "4"
        assert mod_req.params["validDays"] == "10"

        # reconcile_orders filters conditional_orders by cond_order_id when order_id passed
        rec_match = svc.reconcile_orders("US", order_id="C-1001")
        assert [c.cond_order_id for c in rec_match.conditional_orders] == ["C-1001"]
        rec_miss = svc.reconcile_orders("US", order_id="NO-SUCH-ID")
        assert rec_miss.conditional_orders == []


# ---------------------------------------------------------------------------
# 7. CLI commands: order types, take-profit, stop-loss, trailing-stop, modify
# ---------------------------------------------------------------------------


def test_order_types_cli_offline_json_and_table(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    assert len(list_order_types()) == 18

    flags = _base_flags(mock_gateway)
    all_res = runner.invoke(app, [*flags, "order", "types", "--market", "all"])
    assert all_res.exit_code == 0, all_res.stderr
    env = json.loads(all_res.stdout)
    assert env["ok"] is True
    assert env["meta"]["count"] == 18
    assert mock_gateway.requests == []

    us_cond = runner.invoke(
        app, [*flags, "order", "types", "--market", "US", "--kind", "conditional"]
    )
    assert us_cond.exit_code == 0
    us_cond_env = json.loads(us_cond.stdout)
    assert [item["code"] for item in us_cond_env["data"]] == ["31", "32", "33", "34", "35", "36"]

    hk_reg = runner.invoke(
        app, [*flags, "order", "types", "--market", "HK", "--kind", "regular"]
    )
    assert hk_reg.exit_code == 0
    hk_reg_env = json.loads(hk_reg.stdout)
    assert [item["code"] for item in hk_reg_env["data"]] == ["0", "1", "2", "3", "4", "6", "7"]

    table_res = runner.invoke(app, ["--format", "table", "order", "types", "--market", "SH"])
    assert table_res.exit_code == 0
    assert "limit" in table_res.stdout


def test_order_buy_sell_reject_conditional_types(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    flags = _base_flags(mock_gateway)
    for cmd_name in ("buy", "sell"):
        res = runner.invoke(
            app,
            [
                *flags,
                "order",
                cmd_name,
                "AAPL.US",
                "--qty",
                "10",
                "--price",
                "200",
                "--type",
                "stop-loss-limit",
                "--dry-run",
            ],
        )
        assert res.exit_code == 2
        err = json.loads(res.stderr)
        assert err["error"]["code"] == "USE_CONDITIONAL_ORDER_COMMAND"
    assert mock_gateway.requests == []


def test_conditional_cli_dry_run_confirm_round_trip(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    flags = _base_flags(mock_gateway)
    us_quote = {
        "basicQot": [_mock_quote("AAPL", DataType.US_STOCK, last_price=220.0, lot_size=0)]
    }

    # Mutually exclusive --price / --market-order checks
    bad_both = runner.invoke(
        app,
        [
            *flags,
            "order",
            "stop-loss",
            "AAPL.US",
            "--qty",
            "10",
            "--trigger",
            "200",
            "--price",
            "199",
            "--market-order",
            "--dry-run",
        ],
    )
    assert bad_both.exit_code == 2
    assert json.loads(bad_both.stderr)["error"]["code"] == "INVALID_PRICE_MODE"

    bad_neither = runner.invoke(
        app,
        [
            *flags,
            "order",
            "take-profit",
            "AAPL.US",
            "--qty",
            "10",
            "--trigger",
            "250",
            "--dry-run",
        ],
    )
    assert bad_neither.exit_code == 2
    assert json.loads(bad_neither.stderr)["error"]["code"] == "INVALID_PRICE_MODE"

    # Take-profit limit: cross-process --dry-run -> --confirm
    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
    dry_tp = _run_cli_subprocess(
        [
            *flags,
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
            "--session",
            "extended",
            "--dry-run",
        ]
    )
    assert dry_tp.returncode == 0, dry_tp.stderr
    tp_env = json.loads(dry_tp.stdout)
    assert tp_env["data"]["summary"]["entrust_type"] == "31"
    assert tp_env["data"]["summary"]["entrust_type_name"] == "take-profit-limit"
    assert tp_env["data"]["summary"]["session_type"] == "7"
    tp_token = tp_env["data"]["confirm_token"]
    assert mock_gateway.requests_for(Routes.TRADE_ENTRUST) == []

    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
    live_tp = _run_cli_subprocess(
        [
            *flags,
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
            "--session",
            "extended",
            "--confirm",
            tp_token,
        ]
    )
    assert live_tp.returncode == 0, live_tp.stderr
    tp_req = mock_gateway.requests_for(Routes.TRADE_ENTRUST)[-1]
    assert tp_req.params["entrustType"] == "31"
    assert tp_req.params["entrustBs"] == "2"
    assert tp_req.params["sessionType"] == "7"
    assert tp_req.params["condValue"] == "250"
    assert tp_req.params["validDays"] == "10"
    assert "condTrackType" not in tp_req.params

    # Trailing stop market: --dry-run -> --confirm
    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
    dry_ts = _run_cli_subprocess(
        [
            *flags,
            "order",
            "trailing-stop",
            "AAPL.US",
            "--qty",
            "10",
            "--track-by",
            "spread",
            "--value",
            "3.5",
            "--market-order",
            "--valid-days",
            "7",
            "--dry-run",
        ]
    )
    assert dry_ts.returncode == 0, dry_ts.stderr
    ts_token = json.loads(dry_ts.stdout)["data"]["confirm_token"]

    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
    live_ts = _run_cli_subprocess(
        [
            *flags,
            "order",
            "trailing-stop",
            "AAPL.US",
            "--qty",
            "10",
            "--track-by",
            "spread",
            "--value",
            "3.5",
            "--market-order",
            "--valid-days",
            "7",
            "--confirm",
            ts_token,
        ]
    )
    assert live_ts.returncode == 0, live_ts.stderr
    ts_req = mock_gateway.requests_for(Routes.TRADE_ENTRUST)[-1]
    assert ts_req.params["entrustType"] == "36"
    assert ts_req.params["condTrackType"] == "2"
    assert ts_req.params["condValue"] == "3.5"
    assert ts_req.params["validDays"] == "7"
    assert ts_req.params["entrustPrice"] == ""

    # Conditional order modify via CLI --dry-run -> --confirm
    dry_mod = _run_cli_subprocess(
        [
            *flags,
            "order",
            "modify",
            "C-1001",
            "--symbol",
            "AAPL.US",
            "--qty",
            "10",
            "--price",
            "199",
            "--type",
            "stop-loss-limit",
            "--cond-value",
            "200",
            "--valid-days",
            "10",
            "--dry-run",
        ]
    )
    assert dry_mod.returncode == 0, dry_mod.stderr
    mod_token = json.loads(dry_mod.stdout)["data"]["confirm_token"]

    live_mod = _run_cli_subprocess(
        [
            *flags,
            "order",
            "modify",
            "C-1001",
            "--symbol",
            "AAPL.US",
            "--qty",
            "10",
            "--price",
            "199",
            "--type",
            "stop-loss-limit",
            "--cond-value",
            "200",
            "--valid-days",
            "10",
            "--confirm",
            mod_token,
        ]
    )
    assert live_mod.returncode == 0, live_mod.stderr
    mod_req = mock_gateway.requests_for(Routes.TRADE_CHANGE_ENTRUST)[-1]
    assert mod_req.params["entrustType"] == "33"
    assert mod_req.params["condValue"] == "200"
    assert mod_req.params["validDays"] == "10"
    assert "condTrackType" not in mod_req.params
