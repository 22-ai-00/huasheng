"""Black-box acceptance tests for MarketService, PortfolioService, and TradingService."""

from __future__ import annotations

import pytest

from huasheng import HuashengClient, HuashengConfig, ValidationError
from huasheng.constants import (
    DataType,
    EntrustType,
    HQSubscribeTopicId,
    MktTmType,
    Routes,
    SessionType,
)
from tests.mock_gateway import MockGateway


def _mock_quote(
    code: str,
    data_type: int,
    *,
    last_price: float,
    last_close: float,
    lot_size: int = 100,
    is_suspended: bool = False,
    sec_status: int = 0,
) -> dict[str, object]:
    return {
        "security": {"dataType": data_type, "code": code},
        "isSuspended": is_suspended,
        "openPrice": last_close,
        "highPrice": max(last_price, last_close),
        "lowPrice": min(last_price, last_close) if last_price > 0 else 0.0,
        "lastPrice": last_price,
        "lastClosePrice": last_close,
        "volume": 100000,
        "turnover": 1000000.0,
        "secStatus": sec_status,
        "lotSize": lot_size,
    }


def test_market_service_quotes_auto_subscribe_and_sessions(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote("00700.HK", DataType.HK_STOCK, last_price=410.0, last_close=400.0),
                _mock_quote(
                    "600519.SH", DataType.ASHARE_STOCK, last_price=1500.0, last_close=1500.0
                ),
                _mock_quote(
                    "HSImain.HK",
                    DataType.HK_INDEX_FUTURES,
                    last_price=20200.0,
                    last_close=20000.0,
                ),
            ]
        },
    )

    with HuashengClient(gateway_config) as client:
        quotes = client.market_service.quotes(
            ["700.HK", "600519.SH", "HSImain.HK"]
        )

    assert [q.symbol for q in quotes] == ["00700.HK", "600519.SH", "HSImain.HK"]
    assert quotes[0].change == 10.0
    assert quotes[0].change_pct == 2.5

    sub_reqs = mock_gateway.requests_for(Routes.HQ_SUBSCRIBE)
    assert len(sub_reqs) == 1
    assert sub_reqs[0].params["topicId"] == int(HQSubscribeTopicId.BASIC_QOT)

    qot_reqs = mock_gateway.requests_for(Routes.HQ_BASIC_QOT)
    assert len(qot_reqs) == 1
    assert qot_reqs[0].params["mktTmType"] == int(MktTmType.HK_ASHARE)

    # US & global futures + overnight auto-subscribe=False
    mock_gateway.reset()
    mock_gateway.set_route_data(
        Routes.HQ_BASIC_QOT,
        {
            "basicQot": [
                _mock_quote(
                    "TSLA", DataType.US_STOCK, last_price=250.0, last_close=240.0, lot_size=0
                ),
                _mock_quote(
                    "BRK.B", DataType.US_STOCK, last_price=450.0, last_close=450.0, lot_size=0
                ),
                _mock_quote(
                    "MNQ2506",
                    DataType.FUTURES_MNQ,
                    last_price=21000.0,
                    last_close=20800.0,
                    lot_size=1,
                ),
            ]
        },
    )
    with HuashengClient(gateway_config) as client:
        us_quotes = client.market_service.quotes(
            ["tsla.us", "BRK.B.US", "MNQ2506"],
            session="overnight",
            auto_subscribe=False,
        )
        assert [q.symbol for q in us_quotes] == ["TSLA.US", "BRK.B.US", "MNQ2506"]
        assert mock_gateway.requests_for(Routes.HQ_SUBSCRIBE) == []
        assert (
            mock_gateway.requests_for(Routes.HQ_BASIC_QOT)[0].params["mktTmType"]
            == int(MktTmType.OVERNIGHT)
        )

        # HK-only / US-only guardrails
        with pytest.raises(ValidationError) as hk_err:
            client.market_service.broker("AAPL.US")
        assert hk_err.value.code == "HK_ONLY"
        with pytest.raises(ValidationError) as us_err:
            client.market_service.option_expire_dates("00700.HK")
        assert us_err.value.code == "US_ONLY"


def test_portfolio_service_recomputes_pnl_from_live_quotes_not_unreliable_holds(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """PortfolioService must ignore unreliable marketValue/incomeBalance/lastPrice in holds."""
    # Flat FX format fallback test as well
    mock_gateway.set_route_data(
        Routes.HS_QUERY_RATE_LIST,
        {"hkdRate": "1.0", "usdRate": "7.8", "cnyRate": "1.08"},
    )
    mock_gateway.set_route_handler(
        Routes.TRADE_QUERY_MARGIN_FUND_INFO,
        lambda req: (
            {
                "enableBalance": "10000.00",
                "frozenBalance": "2000.00",
                "fetchBalance": "8000.00",
                "marketValue": "9999999.00",  # Unreliable!
                "currency": "HKD",
            }
            if req.params.get("exchangeType") == "K"
            else {
                "enableBalance": "1000.00",
                "frozenBalance": "0.00",
                "fetchBalance": "1000.00",
                "marketValue": "9999999.00",  # Unreliable!
                "currency": "USD",
            }
        ),
    )
    mock_gateway.set_route_data(
        Routes.TRADE_QUERY_HOLDS_LIST,
        [
            {
                "stockCode": "00700.HK",
                "stockName": "TENCENT",
                "exchangeType": "K",
                "currentAmount": "100",
                "enableAmount": "100",
                "costPrice": "350.00",
                "lastPrice": "1.00",  # Intentionally bogus
                "marketValue": "100.00",  # Intentionally bogus
                "incomeBalance": "-99999.00",  # Intentionally bogus
            },
            {
                "stockCode": "AAPL",
                "stockName": "APPLE",
                "exchangeType": "P",
                "currentAmount": "10",
                "enableAmount": "10",
                "costPrice": "200.00",
                "lastPrice": "1.00",
                "marketValue": "10.00",
                "incomeBalance": "-88888.00",
            },
        ],
    )
    mock_gateway.set_route_handler(
        Routes.HQ_BASIC_QOT,
        lambda req: {
            "basicQot": [
                _mock_quote("00700.HK", DataType.HK_STOCK, last_price=400.0, last_close=395.0)
                if req.params.get("mktTmType") == 0
                else _mock_quote(
                    "AAPL", DataType.US_STOCK, last_price=220.0, last_close=215.0, lot_size=0
                )
            ]
        },
    )

    with HuashengClient(gateway_config) as client:
        summary = client.portfolio_service.portfolio_summary(
            markets=["HK", "US"], base_currency="HKD"
        )

    # HK cash = 12000 HKD; US cash = 1000 USD * 7.8 = 7800 HKD -> total_cash = 19800 HKD
    assert summary.total_cash == 19800.0

    by_sym = {p.symbol: p for p in summary.positions}
    hk_pos = by_sym["00700.HK"]
    us_pos = by_sym["AAPL.US"]

    # HK: 100 * 400 = 40000; cost = 35000; pnl = +5000 (+14.2857%)
    assert hk_pos.live_price == 400.0
    assert hk_pos.market_value == 40000.0
    assert hk_pos.unrealized_pnl == 5000.0
    assert hk_pos.unrealized_pnl_pct == pytest.approx(14.2857, rel=1e-4)

    # US: 10 * 220 = 2200 USD; cost = 2000 USD; pnl = +200 USD (+10.0%) -> * 7.8 HKD
    assert us_pos.live_price == 220.0
    assert us_pos.market_value == 2200.0
    assert us_pos.unrealized_pnl == 200.0
    assert us_pos.market_value_base == pytest.approx(2200.0 * 7.8, rel=1e-4)
    assert us_pos.unrealized_pnl_base == pytest.approx(200.0 * 7.8, rel=1e-4)

    expected_mv_base = 40000.0 + 2200.0 * 7.8
    assert summary.total_market_value == pytest.approx(expected_mv_base, rel=1e-4)
    assert summary.total_equity == pytest.approx(19800.0 + expected_mv_base, rel=1e-4)

    # Open orders and executions helpers
    with HuashengClient(gateway_config) as client:
        open_orders = client.portfolio_service.all_open_orders(["HK"])
        assert len(open_orders) == 1
        assert open_orders[0].entrust_id == "E-10001"
        today_fills = client.portfolio_service.executions("HK")
        assert len(today_fills) == 1
        hist_fills = client.portfolio_service.executions("HK", "20261201", "20261210")
        assert len(hist_fills) == 1

    # portfolio --market all must send exchangeType on every TradeQueryHoldsList call
    mock_gateway.requests.clear()
    with HuashengClient(gateway_config) as client:
        client.portfolio_service.portfolio_summary(markets="all", base_currency="HKD")
    holds_reqs = mock_gateway.requests_for(Routes.TRADE_QUERY_HOLDS_LIST)
    assert len(holds_reqs) == 4
    assert {r.params.get("exchangeType") for r in holds_reqs} == {"K", "P", "t", "v"}


def test_trading_service_pre_trade_guardrails(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        # 1. Suspended stock blocked
        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={
                "basicQot": [
                    _mock_quote(
                        "00700.HK",
                        DataType.HK_STOCK,
                        last_price=400.0,
                        last_close=400.0,
                        is_suspended=True,
                    )
                ]
            },
        )
        with pytest.raises(ValidationError) as exc:
            svc.validate_order(symbol="00700.HK", side="buy", quantity=100, price="400")
        assert exc.value.code == "SUSPENDED"

        # 2. Lot size mismatch blocked, odd-lot ("7") bypasses, US lotSize<=0 skipped
        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={
                "basicQot": [
                    _mock_quote(
                        "00700.HK",
                        DataType.HK_STOCK,
                        last_price=400.0,
                        last_close=400.0,
                        lot_size=100,
                    )
                ]
            },
        )
        with pytest.raises(ValidationError) as lot_exc:
            svc.validate_order(symbol="00700.HK", side="buy", quantity=50, price="400")
        assert lot_exc.value.code == "INVALID_LOT_SIZE"

        odd_res = svc.validate_order(
            symbol="00700.HK",
            side="buy",
            quantity=50,
            price="400",
            entrust_type=EntrustType.ODD_LOT,
        )
        assert odd_res.valid is True

        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={
                "basicQot": [
                    _mock_quote(
                        "AAPL", DataType.US_STOCK, last_price=220.0, last_close=218.0, lot_size=0
                    )
                ]
            },
        )
        us_res = svc.validate_order(symbol="AAPL.US", side="buy", quantity=3, price="220")
        assert us_res.valid is True

        # 3. lastPrice <= 0 skips deviation without ZeroDivisionError and emits warning
        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={
                "basicQot": [
                    _mock_quote(
                        "AAPL", DataType.US_STOCK, last_price=0.0, last_close=0.0, lot_size=0
                    )
                ]
            },
        )
        zero_res = svc.validate_order(symbol="AAPL.US", side="buy", quantity=1, price="220")
        assert zero_res.valid is True
        assert any("skipped price deviation check" in w for w in zero_res.warnings)

        # 4. Excessive price deviation blocked unless allow_price_deviation=True
        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={
                "basicQot": [
                    _mock_quote("00700.HK", DataType.HK_STOCK, last_price=400.0, last_close=400.0)
                ]
            },
        )
        with pytest.raises(ValidationError) as dev_exc:
            svc.validate_order(symbol="00700.HK", side="buy", quantity=100, price="500")
        assert dev_exc.value.code == "PRICE_DEVIATION"

        dev_ok = svc.validate_order(
            symbol="00700.HK",
            side="buy",
            quantity=100,
            price="500",
            allow_price_deviation=True,
        )
        assert dev_ok.valid is True

        # 5. HK rejects market order (5); US market orders allow empty/zero price
        # and pass lastPrice to TradeQueryMaxAvailableAsset
        mock_gateway.reset()
        with pytest.raises(ValidationError) as hk_mkt_exc:
            svc.validate_order(
                symbol="00700.HK",
                side="buy",
                quantity=100,
                price="",
                entrust_type=EntrustType.MARKET,
            )
        assert hk_mkt_exc.value.code == "UNSUPPORTED_ORDER_TYPE_FOR_MARKET"

        mock_gateway.enqueue_response(
            Routes.HQ_BASIC_QOT,
            data={
                "basicQot": [
                    _mock_quote(
                        "AAPL", DataType.US_STOCK, last_price=220.0, last_close=218.0, lot_size=0
                    )
                ]
            },
        )
        mkt_res = svc.validate_order(
            symbol="AAPL.US",
            side="buy",
            quantity=10,
            price="",
            entrust_type=EntrustType.MARKET,
        )
        assert mkt_res.price == ""
        max_reqs = mock_gateway.requests_for(Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET)
        assert max_reqs[-1].params["entrustPrice"] == "220.0"

        # 6. Insufficient buying power / sellable qty
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
            data={"data": {"longOpenAvailable": "10", "longCloseAvailable": "5"}},
        )
        with pytest.raises(ValidationError) as bp_exc:
            svc.validate_order(symbol="00700.HK", side="buy", quantity=100, price="400")
        assert bp_exc.value.code == "INSUFFICIENT_BUYING_POWER"

        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
            data={"data": {"longOpenAvailable": "500", "longCloseAvailable": "50"}},
        )
        with pytest.raises(ValidationError) as pos_exc:
            svc.validate_order(symbol="00700.HK", side="sell", quantity=100, price="400")
        assert pos_exc.value.code == "INSUFFICIENT_POSITION"

        # 7. Session domain validation & extended-hours support check
        with pytest.raises(ValidationError) as ses_exc:
            svc.validate_order(
                symbol="00700.HK",
                side="buy",
                quantity=100,
                price="400",
                entrust_type=EntrustType.LIMIT,
                session_type=SessionType.COND_ORDER_DEFAULT,
            )
        assert ses_exc.value.code == "INVALID_SESSION_TYPE"

        mock_gateway.enqueue_response(Routes.TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT, data="0")
        with pytest.raises(ValidationError) as ext_exc:
            svc.validate_order(
                symbol="AAPL.US",
                side="buy",
                quantity=1,
                price="400",
                session_type=SessionType.GENERAL_ORDER_YES,
            )
        assert ext_exc.value.code == "EXTENDED_HOURS_UNSUPPORTED"


def test_trading_service_dry_run_preview_and_cross_process_confirm_token(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client1:
        preview = client1.trading_service.preview_order(
            symbol="00700.HK",
            side="buy",
            quantity=100,
            price="400.00",
        )
        assert preview.dry_run is True
        assert preview.confirm_token.startswith("v1.")
        assert mock_gateway.requests_for(Routes.TRADE_ENTRUST) == []

        preview_mod = client1.trading_service.preview_modify(
            order_id="E-10001", symbol="00700.HK", quantity=100, price="402.00"
        )
        preview_cancel = client1.trading_service.preview_cancel(
            order_id="E-10001", symbol="00700.HK"
        )
        assert preview_mod.confirm_token.startswith("v1.")
        assert preview_cancel.confirm_token.startswith("v1.")

    # Simulate a second process loading only config/state_dir from disk
    mock_gateway.reset()
    with HuashengClient(gateway_config) as client2:
        svc2 = client2.trading_service

        # Tampered signature rejected with ZERO Gateway HTTP calls
        tampered = preview.confirm_token[:-4] + "0000"
        with pytest.raises(ValidationError) as bad_sig:
            svc2.place_order(
                symbol="00700.HK",
                side="buy",
                quantity=100,
                price="400.00",
                confirm_token=tampered,
            )
        assert bad_sig.value.subtype == "invalid_confirm_token"
        assert mock_gateway.requests == []

        # Mismatched parameters (qty 200 != 100) rejected with ZERO Gateway HTTP calls
        with pytest.raises(ValidationError) as mismatch:
            svc2.place_order(
                symbol="00700.HK",
                side="buy",
                quantity=200,
                price="400.00",
                confirm_token=preview.confirm_token,
            )
        assert mismatch.value.subtype == "invalid_confirm_token"
        assert mock_gateway.requests == []

        # Expired token rejected with ZERO Gateway HTTP calls
        expired_tok, _ = svc2.issue_confirm_token(
            "order.place",
            {"exchange_type": "K", "stock_code": "00700.HK"},
            ttl_seconds=10,
            now=1000,
        )
        with pytest.raises(ValidationError) as exp_exc:
            svc2.verify_confirm_token(
                expired_tok,
                "order.place",
                {"exchange_type": "K", "stock_code": "00700.HK"},
                now=1020,
            )
        assert exp_exc.value.subtype == "expired_confirm_token"
        assert mock_gateway.requests == []

        # Exact match executes TradeEntrust cleanly (price "400" == "400.00" canonically)
        res = svc2.place_order(
            symbol="00700.HK",
            side="buy",
            quantity=100,
            price="400",
            confirm_token=preview.confirm_token,
        )
        assert res.entrust_id == "E-10001"  # type: ignore[union-attr]
        assert len(mock_gateway.requests_for(Routes.TRADE_ENTRUST)) == 1


def test_trading_service_convenience_helpers(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client:
        svc = client.trading_service

        assert svc.buy_limit("00700.HK", 100, "400").entrust_id == "E-10001"  # type: ignore[union-attr]
        assert svc.sell_limit("00700.HK", 100, "400").entrust_id == "E-10001"  # type: ignore[union-attr]

        us_quote = {
            "basicQot": [
                _mock_quote(
                    "AAPL", DataType.US_STOCK, last_price=220.0, last_close=218.0, lot_size=0
                )
            ]
        }
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        assert svc.buy_market("AAPL.US", 10).entrust_id == "E-10001"  # type: ignore[union-attr]
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        assert svc.sell_market("AAPL.US", 10).entrust_id == "E-10001"  # type: ignore[union-attr]

        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        sp = svc.place_stop_profit("AAPL.US", 10, "250", limit_price="249")
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        sl = svc.place_stop_loss("AAPL.US", 10, "200")
        mock_gateway.enqueue_response(Routes.HQ_BASIC_QOT, data=us_quote)
        ts = svc.place_trailing_stop("AAPL.US", 10, "5")
        assert sp.entrust_id == "E-10001"  # type: ignore[union-attr]
        assert sl.entrust_id == "E-10001"  # type: ignore[union-attr]
        assert ts.entrust_id == "E-10001"  # type: ignore[union-attr]

        # Verify conditional entrust types & condTrackType/validDays sent on wire
        entrust_reqs = mock_gateway.requests_for(Routes.TRADE_ENTRUST)
        cond_reqs = entrust_reqs[-3:]
        assert [r.params["entrustType"] for r in cond_reqs] == [
            EntrustType.COND_STOP_PROFIT_POINT.value,
            EntrustType.COND_STOP_LOSS_MARKET.value,
            EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
        ]
        assert "condTrackType" not in cond_reqs[0].params
        assert cond_reqs[0].params["validDays"] == "1"
        assert "condTrackType" not in cond_reqs[1].params
        assert cond_reqs[1].params["validDays"] == "1"
        assert cond_reqs[2].params["condTrackType"] == "1"
        assert cond_reqs[2].params["validDays"] == "1"

        assert svc.modify_order("E-10001", "00700.HK", 100, "405").entrust_id == "E-10001"  # type: ignore[union-attr]
        assert svc.cancel_order("E-10001", "00700.HK").entrust_id == "E-10001"  # type: ignore[union-attr]

        dry_cancel_all = svc.cancel_all_open_orders("HK", dry_run=True)
        assert dry_cancel_all.dry_run is True  # type: ignore[union-attr]
        assert mock_gateway.requests_for(Routes.TRADE_BATCH_CANCEL_ENTRUST) == []

        live_cancel_all = svc.cancel_all_open_orders("HK")
        assert live_cancel_all["cancelled_count"] == 2  # type: ignore[index]
        assert len(mock_gateway.requests_for(Routes.TRADE_BATCH_CANCEL_ENTRUST)) == 1

        reconciled = svc.reconcile_orders("HK", order_id="E-10001")
        assert len(reconciled.orders) == 1
        assert len(reconciled.executions) == 1
