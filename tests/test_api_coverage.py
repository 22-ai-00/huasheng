"""Black-box parity tests exercising all 54 official Huasheng HTTP routes via HuashengClient."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

import huasheng
from huasheng import HuashengClient, HuashengConfig
from huasheng.constants import (
    ALL_ROUTES,
    AlgoActionType,
    AlgoEntrustType,
    AlgoSensitivity,
    AlgoType,
    CycType,
    DepthBookType,
    Direction,
    EntrustBs,
    EntrustType,
    ExchangeType,
    ExRightFlag,
    FuturesEntrustBs,
    FuturesEntrustType,
    HQSubscribeTopicId,
    MktTmType,
    OptionPriceFlag,
    OptionType,
    RateType,
    Routes,
    SessionType,
)
from huasheng.models.common import extract_list
from tests.mock_gateway import MockGateway, RecordedHttpRequest

RouteInvoker = Callable[[HuashengClient], Any]
WireAssertFn = Callable[[RecordedHttpRequest, Any], None]


def _route_cases() -> list[tuple[str, RouteInvoker, WireAssertFn]]:
    def _assert_basic(req: RecordedHttpRequest, res: Any) -> None:
        assert req.route == Routes.HQ_BASIC_QOT
        assert req.params["mktTmType"] == 0
        assert req.params["security"] == [{"dataType": 10000, "code": "00700.HK"}]
        assert len(res) == 1
        assert res[0].last_price == 400.0

    def _assert_login(req: RecordedHttpRequest, res: Any) -> None:
        assert req.params["password"] == "W1U8iZIppSE+mBMtzy9vZQ=="
        assert res.success is True

    def _assert_entrust(req: RecordedHttpRequest, res: Any) -> None:
        assert req.params["iceBergDisplaySize"] == "50"
        assert req.params["stockCode"] == "00700.HK"
        assert res.entrust_id == "E-10001"

    def _assert_batch_cancel(req: RecordedHttpRequest, res: Any) -> None:
        assert req.params["entrustId"] == ["E-10001", "E-10002"]
        assert res.success_entrust_id == ["E-10001", "E-10002"]

    def _assert_real_entrust(req: RecordedHttpRequest, res: Any) -> None:
        assert req.params["entrustId"] == ["E-10001"]
        assert len(res) == 1
        assert res[0].entrust_id == "E-10001"

    def _assert_algo_list(req: RecordedHttpRequest, res: Any) -> None:
        assert req.params["exchangeType"] == "K"
        assert req.params["stockCode"] == "00700.HK"
        assert "exchange_type" not in req.params
        assert "stock_code" not in req.params
        assert len(res) == 1

    def _assert_futures_product(req: RecordedHttpRequest, res: Any) -> None:
        assert req.params["stockCode"] == ["HSI2506.HK"]
        assert len(res) == 1
        assert res[0].prod_code == "HSI2506.HK"

    def _noop(_req: RecordedHttpRequest, res: Any) -> None:
        assert res is not None

    return [
        # A. Common & FX (1)
        (
            Routes.HS_QUERY_RATE_LIST,
            lambda c: c.common.query_rate_list(RateType.EXCHANGE),
            lambda req, res: (
                assert_eq(req.params["rateType"], "0"),
                assert_eq(res["USD"]["HKD"], "7.8000"),
            ),
        ),
        # B. Session & Push Control (4)
        (Routes.TRADE_LOGIN, lambda c: c.session.trade_login("123456"), _assert_login),
        (Routes.TRADE_LOGOUT, lambda c: c.session.trade_logout(), _noop),
        (Routes.TRADE_SUBSCRIBE, lambda c: c.session.trade_subscribe(), _noop),
        (Routes.TRADE_UNSUBSCRIBE, lambda c: c.session.trade_unsubscribe(), _noop),
        # C. Account, Funds, Positions & Cash Flow (4)
        (
            Routes.TRADE_QUERY_MARGIN_FUND_INFO,
            lambda c: c.account.query_margin_fund_info(ExchangeType.K),
            lambda req, res: assert_eq(req.params["exchangeType"], "K"),
        ),
        (
            Routes.TRADE_QUERY_HOLDS_LIST,
            lambda c: c.account.query_holds_list(ExchangeType.K),
            lambda _req, res: assert_eq(res[0].stock_code, "00700.HK"),
        ),
        (
            Routes.TRADE_QUERY_REAL_FUND_JOUR_LIST,
            lambda c: c.account.query_real_fund_jour_list(ExchangeType.K),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_HISTORY_FUND_JOUR_LIST,
            lambda c: c.account.query_history_fund_jour_list(
                ExchangeType.K, "20261201", "20261210"
            ),
            _noop,
        ),
        # D. Stock / Option Orders, Margin & Pre-Trade Queries (16)
        (
            Routes.TRADE_ENTRUST,
            lambda c: c.orders.place_order(
                ExchangeType.K,
                "00700.HK",
                EntrustBs.BUY,
                EntrustType.ICEBERG_LIMIT,
                100,
                "400.00",
                session_type=SessionType.GENERAL_ORDER_NO,
                iceberg_display_size=50,
            ),
            _assert_entrust,
        ),
        (
            Routes.TRADE_CANCEL_ENTRUST,
            lambda c: c.orders.cancel_order("E-10001", ExchangeType.K, "00700.HK"),
            _noop,
        ),
        (
            Routes.TRADE_BATCH_CANCEL_ENTRUST,
            lambda c: c.orders.batch_cancel_orders(ExchangeType.K, ["E-10001", "E-10002"]),
            _assert_batch_cancel,
        ),
        (
            Routes.TRADE_CHANGE_ENTRUST,
            lambda c: c.orders.modify_order(
                ExchangeType.K, "E-10001", "00700.HK", 100, "405.00"
            ),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
            lambda c: c.orders.query_max_available_asset(
                ExchangeType.K, "00700.HK", "400.00", EntrustType.LIMIT
            ),
            lambda _req, res: assert_eq(res.long_open_available, "200"),
        ),
        (
            Routes.TRADE_QUERY_REAL_ENTRUST_LIST,
            lambda c: c.orders.query_real_entrust_list(
                ExchangeType.K, entrust_ids=["E-10001"]
            ),
            _assert_real_entrust,
        ),
        (
            Routes.TRADE_QUERY_HISTORY_ENTRUST_LIST,
            lambda c: c.orders.query_history_entrust_list(
                ExchangeType.K, "20261201", "20261210"
            ),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_REAL_DELIVER_LIST,
            lambda c: c.orders.query_real_deliver_list(ExchangeType.K),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_HISTORY_DELIVER_LIST,
            lambda c: c.orders.query_history_deliver_list(
                ExchangeType.K, "20261201", "20261210"
            ),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_REAL_COND_ORDER_LIST,
            lambda c: c.orders.query_real_cond_order_list(ExchangeType.P, stock_code="AAPL"),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_HISTORY_COND_ORDER_LIST,
            lambda c: c.orders.query_history_cond_order_list(
                ExchangeType.P, "2026-12-01 00:00:00", "2026-12-10 23:59:59"
            ),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT,
            lambda c: c.orders.query_before_and_after_support(ExchangeType.P, "AAPL"),
            lambda _req, res: assert_eq(res.supported, True),
        ),
        (
            Routes.TRADE_QUERY_MARGIN_FULL_INFO,
            lambda c: c.orders.query_margin_full_info(10000, "00700.HK"),
            _noop,
        ),
        (
            Routes.TRADE_QUERY_BUY_AMOUNT,
            lambda c: c.orders.query_buy_amount(ExchangeType.K, "00700.HK", "400.00"),
            lambda _req, res: assert_eq(res.enable_amount, "200"),
        ),
        (
            Routes.TRADE_QUERY_SELL_AMOUNT,
            lambda c: c.orders.query_sell_amount(ExchangeType.K, "00700.HK"),
            lambda _req, res: assert_eq(res.enable_amount, "100"),
        ),
        (
            Routes.TRADE_QUERY_STOCK_SHORT_INFO,
            lambda c: c.orders.query_stock_short_info(ExchangeType.P, "AAPL"),
            lambda _req, res: assert_eq(res.stock_code, "AAPL"),
        ),
        # E. Algo Trading (7)
        (
            Routes.ALGO_ADD_ORDER,
            lambda c: c.algo.add_order(
                "00700.HK",
                ExchangeType.K,
                AlgoEntrustType.LIMIT,
                "400.00",
                500,
                EntrustBs.BUY,
                AlgoType.VWAP,
                SessionType.GENERAL_ORDER_NO,
                100,
                AlgoSensitivity.NEUTRAL,
            ),
            _noop,
        ),
        (
            Routes.ALGO_CANCEL_ORDER,
            lambda c: c.algo.cancel_order(ExchangeType.K, "A-1001"),
            _noop,
        ),
        (
            Routes.ALGO_CANCEL_ENTRUST,
            lambda c: c.algo.cancel_sub_order(ExchangeType.K, "A-1001", "AE-1"),
            _noop,
        ),
        (
            Routes.ALGO_CHANGE_ORDER,
            lambda c: c.algo.modify_order("A-1001", ExchangeType.K, "00700.HK", "401.00", 500),
            _noop,
        ),
        (
            Routes.ALGO_ACTION_ORDER,
            lambda c: c.algo.action_order(
                "A-1001", ExchangeType.K, AlgoActionType.STOP, AlgoType.VWAP
            ),
            _noop,
        ),
        (
            Routes.ALGO_QUERY_ORDER_LIST,
            lambda c: c.algo.query_order_list(
                "20261201",
                "20261210",
                exchange_type=ExchangeType.K,
                stock_code="00700.HK",
            ),
            _assert_algo_list,
        ),
        (
            Routes.ALGO_QUERY_ENTRUST_ID_LIST,
            lambda c: c.algo.query_sub_order_id_list("A-1001", "20261210", ExchangeType.K),
            lambda _req, res: assert_eq(res, ["AE-1001", "AE-1002"]),
        ),
        # F. Futures Trading (11)
        (Routes.FUTURES_QUERY_FUND_INFO, lambda c: c.futures.query_fund_info(), _noop),
        (
            Routes.FUTURES_QUERY_HOLDS_LIST,
            lambda c: c.futures.query_holds_list(),
            lambda _req, res: assert_eq(len(res.holds_list), 1),
        ),
        (
            Routes.FUTURES_QUERY_MAX_BUY_SELL_AMOUNT,
            lambda c: c.futures.query_max_buy_sell_amount("HSI2506.HK"),
            lambda _req, res: assert_eq(res.max_buy_amount, 5),
        ),
        (
            Routes.FUTURES_QUERY_PRODUCT_INFO,
            lambda c: c.futures.query_product_info(["HSI2506.HK"]),
            _assert_futures_product,
        ),
        (
            Routes.FUTURES_ENTRUST,
            lambda c: c.futures.place_order(
                "HSI2506.HK",
                FuturesEntrustType.LIMIT,
                "20100.0",
                2,
                FuturesEntrustBs.BUY,
            ),
            _noop,
        ),
        (
            Routes.FUTURES_CANCEL_ENTRUST,
            lambda c: c.futures.cancel_order("FE-1001", "HSI2506.HK"),
            _noop,
        ),
        (
            Routes.FUTURES_MODIFY_ENTRUST,
            lambda c: c.futures.modify_order(
                "FE-1001", "HSI2506.HK", "20150.0", 2, FuturesEntrustBs.BUY
            ),
            _noop,
        ),
        (
            Routes.FUTURES_QUERY_REAL_ENTRUST_LIST,
            lambda c: c.futures.query_real_entrust_list(),
            lambda _req, res: assert_eq(len(res), 1),
        ),
        (
            Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
            lambda c: c.futures.query_history_entrust_list("20261201", "20261210"),
            lambda _req, res: assert_eq(len(res.data), 1),
        ),
        (
            Routes.FUTURES_QUERY_REAL_DELIVER_LIST,
            lambda c: c.futures.query_real_deliver_list(),
            lambda _req, res: assert_eq(len(res), 1),
        ),
        (
            Routes.FUTURES_QUERY_HISTORY_DELIVER_LIST,
            lambda c: c.futures.query_history_deliver_list("20261201", "20261210"),
            lambda _req, res: assert_eq(len(res.data), 1),
        ),
        # G. Market Data Pull & Subscription (11)
        (
            Routes.HQ_BASIC_QOT,
            lambda c: c.market.query_basic_qot(
                [{"dataType": 10000, "code": "00700.HK"}],
                mkt_tm_type=MktTmType.HK_ASHARE,
            ),
            _assert_basic,
        ),
        (
            Routes.HQ_ORDER_BOOK,
            lambda c: c.market.query_order_book(
                {"dataType": 10000, "code": "00700.HK"},
                mkt_tm_type=MktTmType.HK_ASHARE,
                depth_book_type=DepthBookType.DEFAULT,
            ),
            lambda _req, res: assert_eq(len(res.bid_list), 1),
        ),
        (
            Routes.HQ_KL,
            lambda c: c.market.query_kline(
                {"dataType": 10000, "code": "00700.HK"},
                "20261210",
                Direction.QUERY_LEFT,
                ExRightFlag.QFQ,
                CycType.DAY,
                10,
            ),
            lambda _req, res: assert_eq(len(res.kline), 1),
        ),
        (
            Routes.HQ_TIME_SHARE,
            lambda c: c.market.query_time_share(
                {"dataType": 10000, "code": "00700.HK"},
                mkt_tm_type=MktTmType.HK_ASHARE,
            ),
            lambda _req, res: assert_eq(len(res.time_share), 1),
        ),
        (
            Routes.HQ_TICKER,
            lambda c: c.market.query_ticker(
                {"dataType": 10000, "code": "00700.HK"},
                limit=50,
                mkt_tm_type=MktTmType.HK_ASHARE,
            ),
            lambda _req, res: assert_eq(len(res.ticker), 1),
        ),
        (
            Routes.HQ_BROKER,
            lambda c: c.market.query_broker({"dataType": 10000, "code": "00700.HK"}),
            lambda _req, res: assert_eq(len(res.ask_list), 1),
        ),
        (
            Routes.HQ_US_OPTION_CHAIN_EXPIRE_DATE,
            lambda c: c.market.query_us_option_chain_expire_date("AAPL"),
            lambda _req, res: assert_eq(len(res), 2),
        ),
        (
            Routes.HQ_US_OPTION_CHAIN_CODE,
            lambda c: c.market.query_us_option_chain_code(
                "AAPL",
                "2026/12/18",
                flag_in_out=OptionPriceFlag.PRICE_IN,
                option_type=OptionType.CALL,
            ),
            lambda _req, res: assert_eq(len(res), 2),
        ),
        (
            Routes.HQ_US_OVERNIGHT_TRADE_CODES,
            lambda c: c.market.query_us_overnight_trade_codes(),
            lambda _req, res: assert_eq(res, ["AAPL", "TSLA"]),
        ),
        (
            Routes.HQ_SUBSCRIBE,
            lambda c: c.market.subscribe(
                HQSubscribeTopicId.BASIC_QOT,
                [{"dataType": 10000, "code": "00700.HK"}],
            ),
            _noop,
        ),
        (
            Routes.HQ_UNSUBSCRIBE,
            lambda c: c.market.unsubscribe(
                HQSubscribeTopicId.BASIC_QOT,
                [{"dataType": 10000, "code": "00700.HK"}],
            ),
            _noop,
        ),
    ]


def assert_eq(actual: Any, expected: Any) -> None:
    assert actual == expected


ROUTE_CASES = _route_cases()


def test_route_cases_cover_100_percent_of_all_routes() -> None:
    assert len(ALL_ROUTES) == 54
    covered = {route for route, _, _ in ROUTE_CASES}
    assert covered == ALL_ROUTES


@pytest.mark.parametrize(("route", "invoker", "verifier"), ROUTE_CASES)
def test_all_54_endpoints_end_to_end(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    route: str,
    invoker: RouteInvoker,
    verifier: WireAssertFn,
) -> None:
    with HuashengClient(gateway_config) as client:
        result = invoker(client)

    reqs = mock_gateway.requests_for(route)
    assert len(reqs) == 1
    verifier(reqs[0], result)


def test_defensive_response_unwrapping_variants(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    # Pure helper normalization across all shapes
    assert extract_list(None) == []
    assert extract_list({}) == []
    assert extract_list({"data": None}) == []
    assert extract_list([{"a": 1}]) == [{"a": 1}]
    assert extract_list({"data": [{"a": 1}]}) == [{"a": 1}]
    assert extract_list({"a": 1}) == [{"a": 1}]
    assert extract_list({"data": {"a": 1}}) == [{"a": 1}]

    with HuashengClient(gateway_config) as client:
        # Wrapped holdsList envelope returned by live Huasheng Gateway
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_HOLDS_LIST,
            data={
                "holdsList": [
                    {
                        "stockCode": "00700",
                        "exchangeType": "K",
                        "currentAmount": "100",
                        "costPrice": "300",
                    }
                ]
            },
        )
        holds_wrapped = client.account.query_holds_list(ExchangeType.K)
        assert len(holds_wrapped) == 1
        assert holds_wrapped[0].stock_code == "00700"

        # Single-dict ambiguity on TradeQueryHoldsList
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_HOLDS_LIST,
            data={"stockCode": "AAPL", "exchangeType": "P", "currentAmount": "10"},
        )
        holds_single = client.account.query_holds_list(ExchangeType.P)
        assert len(holds_single) == 1
        assert holds_single[0].stock_code == "AAPL"

        # Empty dict on TradeQueryHoldsList -> []
        mock_gateway.enqueue_response(Routes.TRADE_QUERY_HOLDS_LIST, data={})
        assert client.account.query_holds_list(ExchangeType.P) == []

        # Flat vs nested data.data on TradeEntrust & TradeQueryBeforeAndAfterSupport
        mock_gateway.enqueue_response(Routes.TRADE_ENTRUST, data="E-FLAT-99")
        res_flat = client.orders.place_order(
            ExchangeType.P, "AAPL", EntrustBs.BUY, EntrustType.LIMIT, 1, "200"
        )
        assert res_flat.entrust_id == "E-FLAT-99"

        mock_gateway.enqueue_response(Routes.TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT, data="0")
        sup = client.orders.query_before_and_after_support(ExchangeType.P, "AAPL")
        assert sup.supported is False


def test_auto_pagination_cursor_and_page_helpers(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with HuashengClient(gateway_config) as client:
        # Cursor pagination: query_all_real_entrust_list (query_count=2)
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_REAL_ENTRUST_LIST,
            data={
                "data": [
                    {"entrustId": "E-1", "queryParamStr": "c-1"},
                    {"entrustId": "E-2", "queryParamStr": "c-2"},
                ]
            },
        )
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_REAL_ENTRUST_LIST,
            data={"data": [{"entrustId": "E-3", "queryParamStr": "c-3"}]},
        )
        all_orders = client.orders.query_all_real_entrust_list(ExchangeType.K, query_count=2)
        assert [o.entrust_id for o in all_orders] == ["E-1", "E-2", "E-3"]
        reqs = mock_gateway.requests_for(Routes.TRADE_QUERY_REAL_ENTRUST_LIST)
        assert len(reqs) == 2
        assert reqs[0].params["queryParamStr"] == "0"
        assert reqs[1].params["queryParamStr"] == "c-2"

        # Page pagination: query_all_real_cond_order_list
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_REAL_COND_ORDER_LIST,
            data={
                "data": [{"condOrderId": "C-1"}, {"condOrderId": "C-2"}],
                "curPageNo": 1,
                "curPageSize": 2,
                "totalPages": 2,
            },
        )
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_REAL_COND_ORDER_LIST,
            data={
                "data": [{"condOrderId": "C-3"}],
                "curPageNo": 2,
                "curPageSize": 2,
                "totalPages": 2,
            },
        )
        all_conds = client.orders.query_all_real_cond_order_list(ExchangeType.P, page_size=2)
        assert [c.cond_order_id for c in all_conds] == ["C-1", "C-2", "C-3"]

        # Futures page pagination with lastPage flag
        mock_gateway.enqueue_response(
            Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
            data={
                "data": [{"entrustId": "FE-1"}, {"entrustId": "FE-2"}],
                "curPageNo": 1,
                "lastPage": 0,
            },
        )
        mock_gateway.enqueue_response(
            Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
            data={
                "data": [{"entrustId": "FE-3"}],
                "curPageNo": 2,
                "lastPage": 1,
            },
        )
        all_fut = client.futures.query_all_history_entrust_list(
            "20261201", "20261210", page_size=2
        )
        assert [f.entrust_id for f in all_fut] == ["FE-1", "FE-2", "FE-3"]


def test_top_level_exports_and_health_check(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    for name in huasheng.__all__:
        assert hasattr(huasheng, name)

    with HuashengClient(gateway_config) as client:
        health = client.health_check()
        assert health["http_reachable"] is True
        assert health["tcp_reachable"] is True
        assert health["healthy"] is True
        assert client.is_healthy(check_tcp=True) is True
