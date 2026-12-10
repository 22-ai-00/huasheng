"""Stock & option orders, conditional orders, margin, and pre-trade API endpoints (16 routes)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from decimal import Decimal
from typing import Any

from huasheng.api.common import BaseAPI
from huasheng.constants import (
    ClientType,
    CondTrackType,
    EntrustBs,
    EntrustType,
    ExchangeType,
    Routes,
    SessionType,
)
from huasheng.models.common import (
    BeforeAndAfterSupport,
    EntrustResult,
    extract_dict,
    extract_list,
)
from huasheng.models.orders import (
    BatchCancelResult,
    BuyAmountInfo,
    CondOrder,
    CondOrderPage,
    DeliverItem,
    EntrustOrder,
    MarginFullInfo,
    MaxAvailableAsset,
    SellAmountInfo,
    StockShortInfo,
)

_CONDITIONAL_ENTRUST_TYPES = frozenset(
    {
        EntrustType.COND_STOP_PROFIT_POINT.value,
        EntrustType.COND_STOP_PROFIT_MARKET.value,
        EntrustType.COND_STOP_LOSS_POINT.value,
        EntrustType.COND_STOP_LOSS_MARKET.value,
        EntrustType.COND_TRACK_STOP_LOSS_POINT.value,
        EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
    }
)


class OrdersAPI(BaseAPI):
    """All 16 stock/option order, execution, conditional order, and margin endpoints."""

    def place_order(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str,
        entrust_bs: str | EntrustBs,
        entrust_type: str | EntrustType,
        entrust_amount: str | int,
        entrust_price: str | float | Decimal = "",
        *,
        session_type: str | SessionType | None = None,
        exchange: str | None = None,
        iceberg_display_size: str | int | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: str | int | None = None,
        client_type: int = int(ClientType.INTERNET),
    ) -> EntrustResult:
        """Place a regular or conditional order (`POST /trade/TradeEntrust`)."""
        etype = str(entrust_type)
        if session_type is None or str(session_type) == "":
            eff_session = (
                SessionType.COND_ORDER_DEFAULT.value
                if etype in _CONDITIONAL_ENTRUST_TYPES
                else SessionType.GENERAL_ORDER_NO.value
            )
        else:
            eff_session = str(session_type)

        params: dict[str, Any] = {
            "exchangeType": str(exchange_type),
            "stockCode": stock_code,
            "entrustBs": str(entrust_bs),
            "entrustType": etype,
            "entrustAmount": str(entrust_amount),
            "entrustPrice": str(entrust_price),
            "sessionType": eff_session,
            "clientType": int(client_type),
        }
        if exchange is not None:
            params["exchange"] = exchange
        if iceberg_display_size is not None:
            params["iceBergDisplaySize"] = str(iceberg_display_size)
        if cond_track_type is not None:
            params["condTrackType"] = str(cond_track_type)
        if cond_value is not None:
            params["condValue"] = str(cond_value)
        if valid_days is not None:
            params["validDays"] = str(valid_days)

        raw = self._post(Routes.TRADE_ENTRUST, params)
        return EntrustResult.from_gateway(raw, id_field="entrust_id")

    def cancel_order(
        self,
        entrust_id: str,
        exchange_type: str | ExchangeType,
        stock_code: str,
        *,
        entrust_amount: str | int | None = None,
        entrust_price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType | None = None,
    ) -> EntrustResult:
        """Cancel a single order (`POST /trade/TradeCancelEntrust`)."""
        params: dict[str, Any] = {
            "entrustId": entrust_id,
            "exchangeType": str(exchange_type),
            "stockCode": stock_code,
        }
        if entrust_amount is not None:
            params["entrustAmount"] = str(entrust_amount)
        if entrust_price is not None:
            params["entrustPrice"] = str(entrust_price)
        if entrust_type is not None:
            params["entrustType"] = str(entrust_type)

        raw = self._post(Routes.TRADE_CANCEL_ENTRUST, params)
        return EntrustResult.from_gateway(raw, id_field="entrust_id")

    def batch_cancel_orders(
        self,
        exchange_type: str | ExchangeType,
        entrust_ids: Sequence[str] | None = None,
    ) -> BatchCancelResult:
        """Batch cancel orders by IDs or entire market (`POST /trade/TradeBatchCancelEntrust`)."""
        params: dict[str, Any] = {"exchangeType": str(exchange_type)}
        if entrust_ids is not None:
            params["entrustId"] = list(entrust_ids)
        raw = self._post(Routes.TRADE_BATCH_CANCEL_ENTRUST, params)
        return BatchCancelResult.model_validate(extract_dict(raw))

    def modify_order(
        self,
        exchange_type: str | ExchangeType,
        entrust_id: str,
        stock_code: str,
        entrust_amount: str | int,
        entrust_price: str | float | Decimal | None = None,
        *,
        entrust_type: str | EntrustType | None = None,
        session_type: str | SessionType | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: str | int | None = None,
    ) -> EntrustResult:
        """Modify an existing regular or conditional order (`POST /trade/TradeChangeEntrust`)."""
        params: dict[str, Any] = {
            "exchangeType": str(exchange_type),
            "entrustId": entrust_id,
            "stockCode": stock_code,
            "entrustAmount": str(entrust_amount),
        }
        if entrust_price is not None:
            params["entrustPrice"] = str(entrust_price)
        if entrust_type is not None:
            params["entrustType"] = str(entrust_type)
        if session_type is not None:
            params["sessionType"] = str(session_type)
        if cond_track_type is not None:
            params["condTrackType"] = str(cond_track_type)
        if cond_value is not None:
            params["condValue"] = str(cond_value)
        if valid_days is not None:
            params["validDays"] = str(valid_days)

        raw = self._post(Routes.TRADE_CHANGE_ENTRUST, params)
        return EntrustResult.from_gateway(raw, id_field="entrust_id")

    def query_max_available_asset(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str,
        entrust_price: str | float | Decimal,
        entrust_type: str | EntrustType,
    ) -> MaxAvailableAsset:
        """Query max buy/sell qty & option margin (`POST /trade/TradeQueryMaxAvailableAsset`)."""
        raw = self._post(
            Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
            {
                "exchangeType": str(exchange_type),
                "stockCode": stock_code,
                "entrustPrice": str(entrust_price),
                "entrustType": str(entrust_type),
            },
        )
        return MaxAvailableAsset.model_validate(extract_dict(raw))

    def query_real_entrust_list(
        self,
        exchange_type: str | ExchangeType,
        query_count: int = 20,
        query_param_str: str = "0",
        entrust_ids: Sequence[str] | None = None,
    ) -> list[EntrustOrder]:
        """Query today's orders (`POST /trade/TradeQueryRealEntrustList`)."""
        params: dict[str, Any] = {
            "exchangeType": str(exchange_type),
            "queryCount": int(query_count),
            "queryParamStr": str(query_param_str),
        }
        if entrust_ids is not None:
            params["entrustId"] = list(entrust_ids)
        raw = self._post(Routes.TRADE_QUERY_REAL_ENTRUST_LIST, params)
        return [EntrustOrder.model_validate(item) for item in extract_list(raw)]

    def iter_real_entrust_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> Iterator[EntrustOrder]:
        """Iterate across all pages of today's orders via cursor pagination."""
        cursor = "0"
        seen_cursors: set[str] = {cursor}
        for _ in range(max_pages):
            page = self.query_real_entrust_list(
                exchange_type=exchange_type,
                query_count=query_count,
                query_param_str=cursor,
            )
            if not page:
                return
            yield from page
            if len(page) < query_count:
                return
            next_cursor = page[-1].query_param_str
            if not next_cursor or next_cursor in seen_cursors:
                return
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def query_all_real_entrust_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> list[EntrustOrder]:
        """Fetch all pages of today's orders."""
        return list(
            self.iter_real_entrust_list(
                exchange_type,
                query_count=query_count,
                max_pages=max_pages,
            )
        )

    def query_history_entrust_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        query_count: int = 20,
        query_param_str: str = "0",
    ) -> list[EntrustOrder]:
        """Query historical orders (`POST /trade/TradeQueryHistoryEntrustList`)."""
        raw = self._post(
            Routes.TRADE_QUERY_HISTORY_ENTRUST_LIST,
            {
                "exchangeType": str(exchange_type),
                "startDate": start_date,
                "endDate": end_date,
                "queryCount": int(query_count),
                "queryParamStr": str(query_param_str),
            },
        )
        return [EntrustOrder.model_validate(item) for item in extract_list(raw)]

    def iter_history_entrust_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> Iterator[EntrustOrder]:
        """Iterate across all pages of historical orders via cursor pagination."""
        cursor = "0"
        seen_cursors: set[str] = {cursor}
        for _ in range(max_pages):
            page = self.query_history_entrust_list(
                exchange_type=exchange_type,
                start_date=start_date,
                end_date=end_date,
                query_count=query_count,
                query_param_str=cursor,
            )
            if not page:
                return
            yield from page
            if len(page) < query_count:
                return
            next_cursor = page[-1].query_param_str
            if not next_cursor or next_cursor in seen_cursors:
                return
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def query_all_history_entrust_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> list[EntrustOrder]:
        """Fetch all pages of historical orders."""
        return list(
            self.iter_history_entrust_list(
                exchange_type,
                start_date,
                end_date,
                query_count=query_count,
                max_pages=max_pages,
            )
        )

    def query_real_deliver_list(
        self,
        exchange_type: str | ExchangeType,
        query_count: int = 20,
        query_param_str: str = "0",
    ) -> list[DeliverItem]:
        """Query today's executions (`POST /trade/TradeQueryRealDeliverList`)."""
        raw = self._post(
            Routes.TRADE_QUERY_REAL_DELIVER_LIST,
            {
                "exchangeType": str(exchange_type),
                "queryCount": int(query_count),
                "queryParamStr": str(query_param_str),
            },
        )
        return [DeliverItem.model_validate(item) for item in extract_list(raw)]

    def iter_real_deliver_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> Iterator[DeliverItem]:
        """Iterate across all pages of today's executions via cursor pagination."""
        cursor = "0"
        seen_cursors: set[str] = {cursor}
        for _ in range(max_pages):
            page = self.query_real_deliver_list(
                exchange_type=exchange_type,
                query_count=query_count,
                query_param_str=cursor,
            )
            if not page:
                return
            yield from page
            if len(page) < query_count:
                return
            next_cursor = page[-1].query_param_str
            if not next_cursor or next_cursor in seen_cursors:
                return
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def query_all_real_deliver_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> list[DeliverItem]:
        """Fetch all pages of today's executions."""
        return list(
            self.iter_real_deliver_list(
                exchange_type,
                query_count=query_count,
                max_pages=max_pages,
            )
        )

    def query_history_deliver_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        query_count: int = 20,
        query_param_str: str = "0",
    ) -> list[DeliverItem]:
        """Query historical executions (`POST /trade/TradeQueryHistoryDeliverList`)."""
        raw = self._post(
            Routes.TRADE_QUERY_HISTORY_DELIVER_LIST,
            {
                "exchangeType": str(exchange_type),
                "startDate": start_date,
                "endDate": end_date,
                "queryCount": int(query_count),
                "queryParamStr": str(query_param_str),
            },
        )
        return [DeliverItem.model_validate(item) for item in extract_list(raw)]

    def iter_history_deliver_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> Iterator[DeliverItem]:
        """Iterate across all pages of historical executions via cursor pagination."""
        cursor = "0"
        seen_cursors: set[str] = {cursor}
        for _ in range(max_pages):
            page = self.query_history_deliver_list(
                exchange_type=exchange_type,
                start_date=start_date,
                end_date=end_date,
                query_count=query_count,
                query_param_str=cursor,
            )
            if not page:
                return
            yield from page
            if len(page) < query_count:
                return
            next_cursor = page[-1].query_param_str
            if not next_cursor or next_cursor in seen_cursors:
                return
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def query_all_history_deliver_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> list[DeliverItem]:
        """Fetch all pages of historical executions."""
        return list(
            self.iter_history_deliver_list(
                exchange_type,
                start_date,
                end_date,
                query_count=query_count,
                max_pages=max_pages,
            )
        )

    def query_real_cond_order_list(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str | None = None,
        page_no: int = 1,
        page_size: int = 20,
    ) -> CondOrderPage:
        """Query today's conditional orders (`POST /trade/TradeQueryRealCondOrderList`)."""
        params: dict[str, Any] = {
            "exchangeType": str(exchange_type),
            "pageNo": int(page_no),
            "pageSize": int(page_size),
        }
        if stock_code is not None:
            params["stockCode"] = stock_code
        raw = self._post(Routes.TRADE_QUERY_REAL_COND_ORDER_LIST, params)
        return CondOrderPage.from_gateway(raw)

    def iter_real_cond_order_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        stock_code: str | None = None,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> Iterator[CondOrder]:
        """Iterate across all pages of today's conditional orders."""
        for page_no in range(1, max_pages + 1):
            page = self.query_real_cond_order_list(
                exchange_type=exchange_type,
                stock_code=stock_code,
                page_no=page_no,
                page_size=page_size,
            )
            if not page.data:
                return
            yield from page.data
            if page.total_pages is not None and page_no >= page.total_pages:
                return
            if len(page.data) < page_size:
                return

    def query_all_real_cond_order_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        stock_code: str | None = None,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> list[CondOrder]:
        """Fetch all pages of today's conditional orders."""
        return list(
            self.iter_real_cond_order_list(
                exchange_type,
                stock_code=stock_code,
                page_size=page_size,
                max_pages=max_pages,
            )
        )

    def query_history_cond_order_list(
        self,
        exchange_type: str | ExchangeType,
        start_time: str,
        end_time: str,
        stock_code: str | None = None,
        page_no: int = 1,
        page_size: int = 20,
    ) -> CondOrderPage:
        """Query historical conditional orders (`POST /trade/TradeQueryHistoryCondOrderList`)."""
        params: dict[str, Any] = {
            "exchangeType": str(exchange_type),
            "startTime": start_time,
            "endTime": end_time,
            "pageNo": int(page_no),
            "pageSize": int(page_size),
        }
        if stock_code is not None:
            params["stockCode"] = stock_code
        raw = self._post(Routes.TRADE_QUERY_HISTORY_COND_ORDER_LIST, params)
        return CondOrderPage.from_gateway(raw)

    def iter_history_cond_order_list(
        self,
        exchange_type: str | ExchangeType,
        start_time: str,
        end_time: str,
        *,
        stock_code: str | None = None,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> Iterator[CondOrder]:
        """Iterate across all pages of historical conditional orders."""
        for page_no in range(1, max_pages + 1):
            page = self.query_history_cond_order_list(
                exchange_type=exchange_type,
                start_time=start_time,
                end_time=end_time,
                stock_code=stock_code,
                page_no=page_no,
                page_size=page_size,
            )
            if not page.data:
                return
            yield from page.data
            if page.total_pages is not None and page_no >= page.total_pages:
                return
            if len(page.data) < page_size:
                return

    def query_all_history_cond_order_list(
        self,
        exchange_type: str | ExchangeType,
        start_time: str,
        end_time: str,
        *,
        stock_code: str | None = None,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> list[CondOrder]:
        """Fetch all pages of historical conditional orders."""
        return list(
            self.iter_history_cond_order_list(
                exchange_type,
                start_time,
                end_time,
                stock_code=stock_code,
                page_size=page_size,
                max_pages=max_pages,
            )
        )

    def query_before_and_after_support(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str,
    ) -> BeforeAndAfterSupport:
        """Query pre/post-market support (`POST /trade/TradeQueryBeforeAndAfterSupport`)."""
        raw = self._post(
            Routes.TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT,
            {"exchangeType": str(exchange_type), "stockCode": stock_code},
        )
        return BeforeAndAfterSupport.from_gateway(raw)

    def query_margin_full_info(
        self,
        data_type: int | str,
        stock_code: str,
    ) -> MarginFullInfo:
        """Query stock margin & short info (`POST /trade/TradeQueryMarginFullInfo`)."""
        raw = self._post(
            Routes.TRADE_QUERY_MARGIN_FULL_INFO,
            {"dataType": str(data_type), "stockCode": stock_code},
        )
        return MarginFullInfo.model_validate(extract_dict(raw))

    def query_buy_amount(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str,
        entrust_price: str | float | Decimal,
        *,
        client_type: int = int(ClientType.INTERNET),
    ) -> BuyAmountInfo:
        """Query max buy quantity (`POST /trade/TradeQueryBuyAmount`, SDK v2.3.0)."""
        raw = self._post(
            Routes.TRADE_QUERY_BUY_AMOUNT,
            {
                "exchangeType": str(exchange_type),
                "stockCode": stock_code,
                "entrustPrice": str(entrust_price),
                "clientType": int(client_type),
            },
        )
        return BuyAmountInfo.model_validate(extract_dict(raw))

    def query_sell_amount(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str,
        *,
        client_type: int = int(ClientType.INTERNET),
    ) -> SellAmountInfo:
        """Query max sell quantity (`POST /trade/TradeQuerySellAmount`, SDK v2.3.0)."""
        raw = self._post(
            Routes.TRADE_QUERY_SELL_AMOUNT,
            {
                "exchangeType": str(exchange_type),
                "stockCode": stock_code,
                "clientType": int(client_type),
            },
        )
        return SellAmountInfo.model_validate(extract_dict(raw))

    def query_stock_short_info(
        self,
        exchange_type: str | ExchangeType,
        stock_code: str,
    ) -> StockShortInfo:
        """Query stock short-sell info (`POST /trade/TradeQueryStockShortInfo`, SDK v2.3.0)."""
        raw = self._post(
            Routes.TRADE_QUERY_STOCK_SHORT_INFO,
            {
                "exchangeType": str(exchange_type),
                "stockCode": stock_code,
            },
        )
        return StockShortInfo.model_validate(extract_dict(raw))


__all__ = ["OrdersAPI"]
