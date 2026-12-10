"""Regression tests for bugs discovered during Gate 2 Challenge Shard 2 probing."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from huasheng import HuashengClient, HuashengConfig, ValidationError
from huasheng.constants import DataType, Routes
from tests.mock_gateway import MockGateway


def _run_cli_subprocess(
    args: list[str],
    *,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from huasheng.cli.app import main; main()", *args],
        env=dict(os.environ),
        text=True,
        capture_output=True,
        timeout=timeout,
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


def test_basic_qot_empty_or_null_numeric_fields_do_not_crash_services_or_cli(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """Empty/null numeric fields from /hq/BasicQot must coerce cleanly instead of crashing."""
    empty_qot_payload = {
        "basicQot": [
            {
                "security": {"dataType": DataType.HK_STOCK, "code": "00700.HK"},
                "isSuspended": False,
                "openPrice": "",
                "highPrice": "",
                "lowPrice": "",
                "lastPrice": "",
                "lastClosePrice": "",
                "lotSize": "",
            }
        ]
    }
    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=empty_qot_payload)

    with HuashengClient(gateway_config) as client:
        res = client.trading_service.validate_order(
            symbol="00700.HK",
            side="buy",
            quantity=100,
            price="400",
        )
        assert res.valid is True
        assert res.last_price == 0.0
        assert any("skipped price deviation check" in w for w in res.warnings)

    # CLI must also return pure JSON without leaking a Pydantic traceback on stderr
    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=empty_qot_payload)
    cli_res = _run_cli_subprocess([*_base_flags(mock_gateway), "quote", "00700.HK"])
    assert cli_res.returncode == 0, cli_res.stderr
    assert cli_res.stderr == ""
    env = json.loads(cli_res.stdout)
    assert env["ok"] is True
    assert env["data"][0]["last_price"] == 0.0


def test_batch_cancel_null_lists_do_not_crash_cancel_all(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """TradeBatchCancelEntrust returning null list fields must not crash cancel_all."""
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_REAL_ENTRUST_LIST,
        {
            "data": [
                {
                    "entrustId": "E-US-1",
                    "stockCode": "AAPL",
                    "exchangeType": "P",
                    "entrustStatus": "2",
                }
            ]
        },
    )
    mock_gateway.set_route_data(
        Routes.TRADE_BATCH_CANCEL_ENTRUST,
        {
            "successEntrustId": None,
            "failCancelEntrust": [{"failEntrustId": "E-US-1", "remark": "market closed"}],
        },
    )

    with HuashengClient(gateway_config) as client:
        res = client.trading_service.cancel_all_open_orders(markets=["US"])

    assert res["targeted_count"] == 1
    assert res["cancelled_count"] == 0
    assert len(res["results"]["P"]["fail_cancel_entrust"]) == 1


@pytest.mark.parametrize(
    "bad_price",
    ["NaN", "Infinity", "-Infinity", Decimal("NaN"), Decimal("Infinity")],
)
def test_validate_order_rejects_non_finite_decimal_prices(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    bad_price: str | Decimal,
) -> None:
    """Non-finite prices (NaN/Infinity) must raise ValidationError, never InvalidOperation."""
    with HuashengClient(gateway_config) as client, pytest.raises(ValidationError):
        client.trading_service.validate_order(
            symbol="00700.HK",
            side="buy",
            quantity=100,
            price=bad_price,
            check_quote=False,
            check_buying_power=False,
        )


def test_modify_and_cancel_order_reject_invalid_price_qty_and_valid_days(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """modify_order and cancel_order must raise ValidationError for invalid qty/price/valid_days."""
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        with pytest.raises(ValidationError):
            svc.modify_order("E-1", "00700.HK", 100, price="0")
        with pytest.raises(ValidationError):
            svc.modify_order("E-1", "00700.HK", 100, price="-5")
        with pytest.raises(ValidationError):
            svc.modify_order("E-1", "00700.HK", 100, price="400", valid_days=0)
        with pytest.raises(ValidationError):
            svc.modify_order("E-1", "00700.HK", 100, price="400", valid_days="abc")

        with pytest.raises(ValidationError):
            svc.cancel_order("E-1", "00700.HK", quantity=0)
        with pytest.raises(ValidationError):
            svc.cancel_order("E-1", "00700.HK", quantity=-5)
        with pytest.raises(ValidationError):
            svc.cancel_order("E-1", "00700.HK", quantity="abc")


def test_algo_and_futures_cli_reject_negative_prices(
    mock_gateway: MockGateway,
) -> None:
    """algo place and futures place must reject negative prices with exit 2."""
    flags = _base_flags(mock_gateway)

    algo_res = _run_cli_subprocess(
        [
            *flags,
            "algo",
            "place",
            "00700.HK",
            "--side",
            "buy",
            "--qty",
            "100",
            "--price",
            "-50",
            "--strategy",
            "vwap",
            "--entrust-type",
            "limit",
            "--session",
            "0",
            "--max-volume",
            "50",
            "--sensitivity",
            "neutral",
            "--dry-run",
        ]
    )
    assert algo_res.returncode == 2
    assert json.loads(algo_res.stderr)["ok"] is False

    fut_res = _run_cli_subprocess(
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
            "-10",
            "--type",
            "limit",
            "--dry-run",
        ]
    )
    assert fut_res.returncode == 2
    assert json.loads(fut_res.stderr)["ok"] is False


def test_confirm_token_negative_ttl_expires_immediately(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """Issuing a confirm_token with ttl_seconds=-1 must produce an already-expired token."""
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service
        tok, _ = svc.issue_confirm_token(
            "order.place",
            {"exchange_type": "K", "stock_code": "00700.HK"},
            ttl_seconds=-1,
            now=1000,
        )
        with pytest.raises(ValidationError) as exc:
            svc.verify_confirm_token(
                tok,
                "order.place",
                {"exchange_type": "K", "stock_code": "00700.HK"},
                now=1000,
            )
        assert exc.value.subtype == "expired_confirm_token"


@pytest.mark.parametrize(
    "bad_args",
    [
        ["order", "buy", "00700.HK", "--qty", "abc", "--price", "400"],
        ["order", "buy", "00700.HK", "--price", "400"],
    ],
)
def test_cli_format_json_emits_json_error_on_typer_usage_errors(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
    bad_args: list[str],
) -> None:
    """Under --format json, Click/Typer parameter errors must emit structured JSON to stderr."""
    res = _run_cli_subprocess([*_base_flags(mock_gateway), *bad_args])
    assert res.returncode == 2
    assert res.stdout == ""
    err_obj = json.loads(res.stderr)
    assert err_obj["ok"] is False
    assert err_obj["error"]["type"] == "validation"
