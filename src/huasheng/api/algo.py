"""Algorithmic trading API endpoints (7 routes)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

from huasheng.api.common import BaseAPI
from huasheng.constants import (
    AlgoActionType,
    AlgoEntrustType,
    AlgoSensitivity,
    AlgoType,
    EntrustBs,
    ExchangeType,
    Routes,
    SessionType,
)
from huasheng.models.algo import AlgoOrder, AlgoOrderResult
from huasheng.models.common import extract_list, extract_str_list


class AlgoAPI(BaseAPI):
    """All 7 `/trade/Algo*` algorithmic order endpoints."""

    def add_order(
        self,
        stock_code: str,
        exchange_type: str | ExchangeType,
        entrust_type: str | AlgoEntrustType,
        entrust_price: str | float | Decimal,
        entrust_amount: str | int,
        entrust_bs: str | EntrustBs,
        target_strategy: str | AlgoType,
        session_type: str | SessionType,
        max_volume: str | int,
        sensitivity: str | AlgoSensitivity,
        *,
        orig_start_time: str | None = None,
        orig_end_time: str | None = None,
        min_amount: str | float | Decimal | None = None,
        show_qty: str | int | None = None,
        qty_percent: str | int | None = None,
        interval: int | None = None,
    ) -> AlgoOrderResult:
        """Place a master algo order (`POST /trade/AlgoAddOrder`)."""
        strategy_param: dict[str, Any] = {
            "maxVolume": str(max_volume),
            "sensitivity": str(sensitivity),
        }
        if orig_start_time is not None:
            strategy_param["origStartTime"] = orig_start_time
        if orig_end_time is not None:
            strategy_param["origEndTime"] = orig_end_time
        if min_amount is not None:
            strategy_param["minAmount"] = str(min_amount)
        if show_qty is not None:
            strategy_param["showQty"] = str(show_qty)
        if qty_percent is not None:
            strategy_param["qtyPercent"] = str(qty_percent)
        if interval is not None:
            strategy_param["interval"] = int(interval)

        params = {
            "stockCode": stock_code,
            "exchangeType": str(exchange_type),
            "entrustType": str(entrust_type),
            "entrustPrice": str(entrust_price),
            "entrustAmount": str(entrust_amount),
            "entrustBs": str(entrust_bs),
            "targetStrategy": str(target_strategy),
            "sessionType": str(session_type),
            "strategyParam": strategy_param,
        }
        raw = self._post(Routes.ALGO_ADD_ORDER, params)
        return AlgoOrderResult.from_gateway(raw, id_field="order_id")

    def cancel_order(
        self,
        exchange_type: str | ExchangeType,
        order_id: str,
    ) -> AlgoOrderResult:
        """Cancel a master algo order (`POST /trade/AlgoCancelOrder`)."""
        raw = self._post(
            Routes.ALGO_CANCEL_ORDER,
            {"exchangeType": str(exchange_type), "orderId": order_id},
        )
        return AlgoOrderResult.from_gateway(raw, id_field="order_id")

    def cancel_sub_order(
        self,
        exchange_type: str | ExchangeType,
        order_id: str,
        sub_order_id: str,
    ) -> AlgoOrderResult:
        """Cancel a child algo order (`POST /trade/AlgoCancelEntrust`)."""
        raw = self._post(
            Routes.ALGO_CANCEL_ENTRUST,
            {
                "exchangeType": str(exchange_type),
                "orderId": order_id,
                "entrustId": sub_order_id,
            },
        )
        return AlgoOrderResult.from_gateway(raw, id_field="entrust_id")

    def modify_order(
        self,
        order_id: str,
        exchange_type: str | ExchangeType,
        stock_code: str,
        entrust_price: str | float | Decimal,
        entrust_amount: str | int,
        *,
        orig_start_time: str | None = None,
        orig_end_time: str | None = None,
        max_volume: str | int | None = None,
        min_amount: str | float | Decimal | None = None,
        sensitivity: str | AlgoSensitivity | None = None,
        show_qty: str | int | None = None,
        qty_percent: str | int | None = None,
    ) -> AlgoOrderResult:
        """Modify a master algo order (`POST /trade/AlgoChangeOrder`)."""
        strategy_param: dict[str, Any] = {}
        if orig_start_time is not None:
            strategy_param["origStartTime"] = orig_start_time
        if orig_end_time is not None:
            strategy_param["origEndTime"] = orig_end_time
        if max_volume is not None:
            strategy_param["maxVolume"] = str(max_volume)
        if min_amount is not None:
            strategy_param["minAmount"] = str(min_amount)
        if sensitivity is not None:
            strategy_param["sensitivity"] = str(sensitivity)
        if show_qty is not None:
            strategy_param["showQty"] = str(show_qty)
        if qty_percent is not None:
            strategy_param["qtyPercent"] = str(qty_percent)

        params = {
            "orderId": order_id,
            "exchangeType": str(exchange_type),
            "stockCode": stock_code,
            "entrustPrice": str(entrust_price),
            "entrustAmount": str(entrust_amount),
            "strategyParam": strategy_param,
        }
        raw = self._post(Routes.ALGO_CHANGE_ORDER, params)
        return AlgoOrderResult.from_gateway(raw, id_field="order_id")

    def action_order(
        self,
        order_id: str,
        exchange_type: str | ExchangeType,
        action: str | AlgoActionType,
        target_strategy: str | AlgoType | None = None,
    ) -> AlgoOrderResult:
        """Start, stop, suspend, or resume a master algo order (`POST /trade/AlgoActionOrder`)."""
        params: dict[str, Any] = {
            "orderId": order_id,
            "exchangeType": str(exchange_type),
            "action": str(action),
        }
        if target_strategy is not None:
            params["targetStrategy"] = str(target_strategy)
        raw = self._post(Routes.ALGO_ACTION_ORDER, params)
        return AlgoOrderResult.from_gateway(raw, id_field="order_id")

    def query_order_list(
        self,
        start_date: str,
        end_date: str,
        page_no: int = 1,
        page_size: int = 30,
        exchange_type: str | ExchangeType | None = None,
        stock_code: str | None = None,
    ) -> list[AlgoOrder]:
        """Query master algo orders (`POST /trade/AlgoQueryOrderList`).

        Uses camelCase `exchangeType` and `stockCode` per official docs (fixing the official
        Python SDK v2.3.0 snake_case bug).
        """
        params: dict[str, Any] = {
            "pageNo": int(page_no),
            "pageSize": int(page_size),
            "startDate": start_date,
            "endDate": end_date,
        }
        if exchange_type is not None:
            params["exchangeType"] = str(exchange_type)
        if stock_code is not None:
            params["stockCode"] = stock_code
        raw = self._post(Routes.ALGO_QUERY_ORDER_LIST, params)
        return [
            AlgoOrder.model_validate(item)
            for item in extract_list(raw, key="algoOrderList")
        ]

    def iter_order_list(
        self,
        start_date: str,
        end_date: str,
        *,
        page_size: int = 30,
        exchange_type: str | ExchangeType | None = None,
        stock_code: str | None = None,
        max_pages: int = 100,
    ) -> Iterator[AlgoOrder]:
        """Iterate across all pages of master algo orders."""
        for page_no in range(1, max_pages + 1):
            page = self.query_order_list(
                start_date=start_date,
                end_date=end_date,
                page_no=page_no,
                page_size=page_size,
                exchange_type=exchange_type,
                stock_code=stock_code,
            )
            if not page:
                return
            yield from page
            if len(page) < page_size:
                return

    def query_all_order_list(
        self,
        start_date: str,
        end_date: str,
        *,
        page_size: int = 30,
        exchange_type: str | ExchangeType | None = None,
        stock_code: str | None = None,
        max_pages: int = 100,
    ) -> list[AlgoOrder]:
        """Fetch all pages of master algo orders."""
        return list(
            self.iter_order_list(
                start_date,
                end_date,
                page_size=page_size,
                exchange_type=exchange_type,
                stock_code=stock_code,
                max_pages=max_pages,
            )
        )

    def query_sub_order_id_list(
        self,
        order_id: str,
        trade_date: str,
        exchange_type: str | ExchangeType,
    ) -> list[str]:
        """Query child order IDs for a master algo order (`POST /trade/AlgoQueryEntrustIdList`)."""
        raw = self._post(
            Routes.ALGO_QUERY_ENTRUST_ID_LIST,
            {
                "orderId": order_id,
                "tradeDate": trade_date,
                "exchangeType": str(exchange_type),
            },
        )
        return extract_str_list(raw, key="entrustId")


__all__ = ["AlgoAPI"]
