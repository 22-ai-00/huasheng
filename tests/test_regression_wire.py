"""Regression tests for Gate 2 empirical probes (Wire, Crypto, Transport, Push, Models & API)."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from huasheng import HuashengClient, HuashengConfig
from huasheng.constants import DEFAULT_TRADE_AES_KEY, ExchangeType, Routes
from huasheng.crypto import decrypt_trade_pin, redact_secrets
from huasheng.errors import SymbolError, ValidationError
from huasheng.models.account import HoldPosition
from huasheng.models.common import EntrustResult, SuccessResult
from huasheng.models.futures import FuturesMaxBuySellAmount, FuturesProductInfo
from huasheng.models.market import (
    BasicQot,
    BrokerEntry,
    KlineBar,
    OrderBook,
    OrderBookEntry,
    TickerItem,
    TimeSharePoint,
)
from huasheng.models.orders import BatchCancelResult, EntrustOrder, MarginFullInfo
from huasheng.symbols import parse_symbol
from tests.mock_gateway import MockGateway


@pytest.mark.parametrize(
    "malformed_symbol",
    [
        "AAPL\n.US",
        "AAPL\x00.US",
        "../../etc/passwd.HK",
        "AAPL'; DROP TABLE--.US",
        "AA PL.US",
        "<script>alert(1)</script>.US",
    ],
)
def test_parse_symbol_rejects_whitespace_control_and_injection_chars(
    malformed_symbol: str,
) -> None:
    """Suffixed symbols containing control chars, whitespace, or injection chars must fail."""
    with pytest.raises(SymbolError):
        parse_symbol(malformed_symbol)


def test_decrypt_trade_pin_wraps_block_length_and_utf8_errors_as_validation_error() -> None:
    """Malformed ciphertext lengths and non-UTF8 plaintexts must raise ValidationError."""
    short_ct = base64.b64encode(b"12345").decode("ascii")
    with pytest.raises(ValidationError):
        decrypt_trade_pin(short_ct, DEFAULT_TRADE_AES_KEY)

    unaligned_ct = base64.b64encode(b"0" * 17).decode("ascii")
    with pytest.raises(ValidationError):
        decrypt_trade_pin(unaligned_ct, DEFAULT_TRADE_AES_KEY)

    # Valid PKCS7-padded ciphertext whose decrypted payload is invalid UTF-8
    key = base64.b64decode(DEFAULT_TRADE_AES_KEY)
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(b"\xff\xfe\xfd") + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    invalid_utf8_ct = base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode(
        "ascii"
    )
    with pytest.raises(ValidationError):
        decrypt_trade_pin(invalid_utf8_ct, DEFAULT_TRADE_AES_KEY)


def test_redact_secrets_masks_camelcase_and_token_suffix_keys() -> None:
    """redact_secrets should mask camelCase wire secret keys and *_token keys."""
    payload = {
        "tradePin": "123456",
        "privateKey": "-----BEGIN PRIVATE KEY-----",
        "nested": [
            {
                "access_token": "tok-access",
                "refresh_token": "tok-refresh",
                "apiKey": "key-123",
                "symbol": "00700.HK",
            }
        ],
    }
    redacted = redact_secrets(payload)
    assert redacted["tradePin"] == "***"
    assert redacted["privateKey"] == "***"
    assert redacted["nested"][0]["access_token"] == "***"
    assert redacted["nested"][0]["refresh_token"] == "***"
    assert redacted["nested"][0]["apiKey"] == "***"
    assert redacted["nested"][0]["symbol"] == "00700.HK"


@pytest.mark.parametrize(
    "qot_payload",
    [
        {
            "security": None,
            "isSuspended": None,
            "openPrice": None,
            "lastPrice": None,
            "volume": None,
            "lotSize": None,
        },
        {
            "openPrice": "",
            "highPrice": "",
            "lowPrice": "",
            "lastPrice": "",
            "lastClosePrice": "",
            "priceSpread": "",
            "volume": "",
            "turnover": "",
            "turnoverRate": "",
            "amplitude": "",
            "lotSize": "",
        },
    ],
)
def test_basic_qot_tolerates_null_and_empty_string_numeric_fields(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    qot_payload: dict[str, Any],
) -> None:
    """BasicQot & MarketAPI.query_basic_qot must tolerate null or '' numeric/bool fields."""
    qot = BasicQot.model_validate(qot_payload)
    assert qot.last_price == 0.0
    assert qot.volume == 0
    assert qot.is_suspended is False

    mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data={"basicQot": [qot_payload]})
    with HuashengClient(gateway_config) as client:
        quotes = client.market.query_basic_qot([{"dataType": 10000, "code": "00700.HK"}])
    assert len(quotes) == 1
    assert quotes[0].last_price == 0.0


def test_market_models_tolerate_null_and_empty_string_numeric_fields() -> None:
    """OrderBook, KlineBar, TimeSharePoint, TickerItem, BrokerEntry tolerate '' and null."""
    ob_entry_empty = OrderBookEntry.model_validate({"level": "", "price": "", "volume": ""})
    assert ob_entry_empty.price == 0.0
    assert ob_entry_empty.volume == 0

    ob_entry_null = OrderBookEntry.model_validate({"level": None, "price": None, "volume": None})
    assert ob_entry_null.price == 0.0

    ob = OrderBook.from_gateway(
        {"spreadLevel": "", "orderBookAskList": None, "orderBookBidList": None}
    )
    assert ob.spread_level is None

    bar = KlineBar.model_validate(
        {
            "date": None,
            "highPrice": "",
            "openPrice": "",
            "lowPrice": "",
            "closePrice": "",
            "lastClosePrice": "",
            "volume": "",
            "turnover": "",
            "timestamp": "",
        }
    )
    assert bar.close_price == 0.0
    assert bar.date == ""

    ts = TimeSharePoint.model_validate(
        {
            "time": None,
            "price": "",
            "lastClosePrice": "",
            "avgPrice": "",
            "volume": "",
            "turnover": "",
        }
    )
    assert ts.price == 0.0

    tick = TickerItem.model_validate(
        {
            "time": None,
            "side": "",
            "price": "",
            "volume": "",
            "turnover": "",
            "type": "",
            "timestamp": "",
        }
    )
    assert tick.price == 0.0

    broker = BrokerEntry.model_validate({"level": "", "item": None})
    assert broker.level == 0
    assert broker.item == ""


def test_trade_and_futures_models_tolerate_null_and_empty_fields() -> None:
    """Account/order/futures/common models tolerate null lists/strings and '' numeric fields."""
    assert SuccessResult.from_gateway({"success": None}).success is True

    entrust_int = EntrustResult.from_gateway({"entrustId": 12345})
    assert entrust_int.entrust_id == "12345"

    hold = HoldPosition.model_validate({"stockCode": None, "lastPrice": ""})
    assert hold.stock_code == ""

    order = EntrustOrder.model_validate(
        {"stockCode": None, "canBeCanceled": "", "canBeUpdated": ""}
    )
    assert order.stock_code == ""
    assert order.can_be_canceled is None

    batch = BatchCancelResult.model_validate(
        {"successEntrustId": None, "failCancelEntrust": None}
    )
    assert batch.success_entrust_id == []
    assert batch.fail_cancel_entrust == []

    margin = MarginFullInfo.model_validate({"rate": None})
    assert margin.rate == []

    fut_max = FuturesMaxBuySellAmount.model_validate(
        {"positionStatus": "", "maxBuyAmount": "", "maxSellAmount": ""}
    )
    assert fut_max.max_buy_amount is None

    fut_prod = FuturesProductInfo.model_validate(
        {"lotSize": "", "decInPrice": "", "isSupportT1": ""}
    )
    assert fut_prod.lot_size is None


def test_futures_history_pagination_stops_at_total_page_no(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """FuturesAPI.iter_history_entrust_list must stop when page_no >= totalPageNo."""
    mock_gateway.enqueue_response(
        Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
        data={"data": [{"entrustId": "FE-1"}], "curPageNo": 1, "totalPageNo": 1},
    )
    mock_gateway.enqueue_response(
        Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
        data={"data": [{"entrustId": "FE-SHOULD-NOT-FETCH"}], "curPageNo": 2, "totalPageNo": 1},
    )

    with HuashengClient(gateway_config) as client:
        items = client.futures.query_all_history_entrust_list(
            "20261201", "20261210", page_size=1, max_pages=5
        )

    assert [item.entrust_id for item in items] == ["FE-1"]
    assert len(mock_gateway.requests_for(Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST)) == 1


def test_cursor_pagination_stops_on_cyclic_duplicate_cursor(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """Cursor pagination must terminate once Gateway repeats a previously seen cursor."""
    for page_idx, cursor in enumerate(("c1", "c2", "c1", "c2"), start=1):
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_REAL_ENTRUST_LIST,
            data={
                "data": [
                    {"entrustId": f"E-p{page_idx}-1", "queryParamStr": cursor},
                    {"entrustId": f"E-p{page_idx}-2", "queryParamStr": cursor},
                ]
            },
        )

    with HuashengClient(gateway_config) as client:
        items = client.orders.query_all_real_entrust_list(
            ExchangeType.K, query_count=2, max_pages=10
        )

    reqs = mock_gateway.requests_for(Routes.TRADE_QUERY_REAL_ENTRUST_LIST)
    assert [req.params["queryParamStr"] for req in reqs] == ["0", "c1", "c2"]
    assert [item.entrust_id for item in items] == [
        "E-p1-1",
        "E-p1-2",
        "E-p2-1",
        "E-p2-2",
        "E-p3-1",
        "E-p3-2",
    ]
