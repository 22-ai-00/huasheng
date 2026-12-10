"""Futures trading API endpoints (11 routes)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from decimal import Decimal
from typing import Any

from huasheng.api.common import BaseAPI
from huasheng.constants import (
    FuturesEntrustBs,
    FuturesEntrustType,
    FuturesOrderOptions,
    FuturesValidTimeType,
    Routes,
)
from huasheng.models.common import extract_dict, extract_list
from huasheng.models.futures import (
    FuturesDeliverItem,
    FuturesEntrustOrder,
    FuturesFundInfo,
    FuturesHistoryPage,
    FuturesHoldsResponse,
    FuturesMaxBuySellAmount,
    FuturesOrderResult,
    FuturesProductInfo,
)


class FuturesAPI(BaseAPI):
    """All 11 `/trade/Futures*` futures account, product, order, and execution endpoints."""

    def query_fund_info(self) -> FuturesFundInfo:
        """Query futures account fund info (`POST /trade/FuturesQueryFundInfo`)."""
        raw = self._post(Routes.FUTURES_QUERY_FUND_INFO, {})
        return FuturesFundInfo.model_validate(extract_dict(raw, key="fundInfo"))

    def query_holds_list(self) -> FuturesHoldsResponse:
        """Query futures positions and fund summary (`POST /trade/FuturesQueryHoldsList`)."""
        raw = self._post(Routes.FUTURES_QUERY_HOLDS_LIST, {})
        return FuturesHoldsResponse.from_gateway(raw)

    def query_max_buy_sell_amount(self, stock_code: str) -> FuturesMaxBuySellAmount:
        """Query max buy/sell contracts (`POST /trade/FuturesQueryMaxBuySellAmount`)."""
        raw = self._post(Routes.FUTURES_QUERY_MAX_BUY_SELL_AMOUNT, {"stockCode": stock_code})
        return FuturesMaxBuySellAmount.model_validate(extract_dict(raw))

    def query_product_info(
        self,
        stock_code_list: Sequence[str],
    ) -> list[FuturesProductInfo]:
        """Query futures contract specifications (`POST /trade/FuturesQueryProductInfo`)."""
        raw = self._post(
            Routes.FUTURES_QUERY_PRODUCT_INFO,
            {"stockCode": list(stock_code_list)},
        )
        return [
            FuturesProductInfo.model_validate(item)
            for item in extract_list(raw, key="productInfoVos")
        ]

    def place_order(
        self,
        stock_code: str,
        entrust_type: str | FuturesEntrustType,
        entrust_price: str | float | Decimal,
        entrust_amount: str | int,
        entrust_bs: str | FuturesEntrustBs,
        valid_time_type: str | FuturesValidTimeType = FuturesValidTimeType.VALID_TODAY,
        valid_time: str | None = None,
        order_options: str | FuturesOrderOptions = FuturesOrderOptions.DEFAULT,
    ) -> FuturesOrderResult:
        """Place a futures order (`POST /trade/FuturesEntrust`)."""
        params: dict[str, Any] = {
            "stockCode": stock_code,
            "entrustType": str(entrust_type),
            "entrustPrice": str(entrust_price),
            "entrustAmount": str(entrust_amount),
            "entrustBs": str(entrust_bs),
            "validTimeType": str(valid_time_type),
            "orderOptions": str(order_options),
        }
        if valid_time is not None:
            params["validTime"] = valid_time
        raw = self._post(Routes.FUTURES_ENTRUST, params)
        return FuturesOrderResult.from_gateway(raw)

    def cancel_order(self, entrust_id: str, stock_code: str) -> FuturesOrderResult:
        """Cancel a futures order (`POST /trade/FuturesCancelEntrust`)."""
        raw = self._post(
            Routes.FUTURES_CANCEL_ENTRUST,
            {"entrustId": entrust_id, "stockCode": stock_code},
        )
        return FuturesOrderResult.from_gateway(raw)

    def modify_order(
        self,
        entrust_id: str,
        stock_code: str,
        entrust_price: str | float | Decimal,
        entrust_amount: str | int,
        entrust_bs: str | FuturesEntrustBs,
        valid_time_type: str | FuturesValidTimeType = FuturesValidTimeType.VALID_TODAY,
        valid_time: str | None = None,
        order_options: str | FuturesOrderOptions = FuturesOrderOptions.DEFAULT,
    ) -> FuturesOrderResult:
        """Modify a futures order (`POST /trade/FuturesModifyEntrust`)."""
        params: dict[str, Any] = {
            "entrustId": entrust_id,
            "stockCode": stock_code,
            "entrustPrice": str(entrust_price),
            "entrustAmount": str(entrust_amount),
            "entrustBs": str(entrust_bs),
            "validTimeType": str(valid_time_type),
            "orderOptions": str(order_options),
        }
        if valid_time is not None:
            params["validTime"] = valid_time
        raw = self._post(Routes.FUTURES_MODIFY_ENTRUST, params)
        return FuturesOrderResult.from_gateway(raw)

    def query_real_entrust_list(self) -> list[FuturesEntrustOrder]:
        """Query today's futures orders (`POST /trade/FuturesQueryRealEntrustList`)."""
        raw = self._post(Routes.FUTURES_QUERY_REAL_ENTRUST_LIST, {})
        return [FuturesEntrustOrder.model_validate(item) for item in extract_list(raw)]

    def query_history_entrust_list(
        self,
        start_date: str,
        end_date: str,
        page_no: int = 1,
        page_size: int = 20,
    ) -> FuturesHistoryPage:
        """Query historical futures orders (`POST /trade/FuturesQueryHistoryEntrustList`)."""
        raw = self._post(
            Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
            {
                "pageNo": int(page_no),
                "pageSize": int(page_size),
                "startDate": start_date,
                "endDate": end_date,
            },
        )
        return FuturesHistoryPage.from_gateway(raw)

    def iter_history_entrust_list(
        self,
        start_date: str,
        end_date: str,
        *,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> Iterator[FuturesEntrustOrder]:
        """Iterate across all pages of historical futures orders."""
        for page_no in range(1, max_pages + 1):
            page = self.query_history_entrust_list(
                start_date=start_date,
                end_date=end_date,
                page_no=page_no,
                page_size=page_size,
            )
            if not page.data:
                return
            yield from page.data
            if page.last_page == 1:
                return
            if (
                page.total_page_no is not None
                and page.total_page_no > 0
                and page_no >= page.total_page_no
            ):
                return
            if len(page.data) < page_size:
                return

    def query_all_history_entrust_list(
        self,
        start_date: str,
        end_date: str,
        *,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> list[FuturesEntrustOrder]:
        """Fetch all pages of historical futures orders."""
        return list(
            self.iter_history_entrust_list(
                start_date,
                end_date,
                page_size=page_size,
                max_pages=max_pages,
            )
        )

    def query_real_deliver_list(self) -> list[FuturesDeliverItem]:
        """Query today's futures executions (`POST /trade/FuturesQueryRealDeliverList`)."""
        raw = self._post(Routes.FUTURES_QUERY_REAL_DELIVER_LIST, {})
        return [FuturesDeliverItem.model_validate(item) for item in extract_list(raw)]

    def query_history_deliver_list(
        self,
        start_date: str,
        end_date: str,
        page_no: int = 1,
        page_size: int = 20,
    ) -> FuturesHistoryPage:
        """Query historical futures executions (`POST /trade/FuturesQueryHistoryDeliverList`)."""
        raw = self._post(
            Routes.FUTURES_QUERY_HISTORY_DELIVER_LIST,
            {
                "pageNo": int(page_no),
                "pageSize": int(page_size),
                "startDate": start_date,
                "endDate": end_date,
            },
        )
        return FuturesHistoryPage.from_gateway(raw)

    def iter_history_deliver_list(
        self,
        start_date: str,
        end_date: str,
        *,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> Iterator[FuturesDeliverItem]:
        """Iterate across all pages of historical futures executions."""
        for page_no in range(1, max_pages + 1):
            page = self.query_history_deliver_list(
                start_date=start_date,
                end_date=end_date,
                page_no=page_no,
                page_size=page_size,
            )
            if not page.data:
                return
            yield from page.data
            if page.last_page == 1:
                return
            if (
                page.total_page_no is not None
                and page.total_page_no > 0
                and page_no >= page.total_page_no
            ):
                return
            if len(page.data) < page_size:
                return

    def query_all_history_deliver_list(
        self,
        start_date: str,
        end_date: str,
        *,
        page_size: int = 20,
        max_pages: int = 100,
    ) -> list[FuturesDeliverItem]:
        """Fetch all pages of historical futures executions."""
        return list(
            self.iter_history_deliver_list(
                start_date,
                end_date,
                page_size=page_size,
                max_pages=max_pages,
            )
        )


__all__ = ["FuturesAPI"]
