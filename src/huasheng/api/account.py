"""Account funds, positions, and cash flow API endpoints with cursor pagination."""

from __future__ import annotations

from collections.abc import Iterator

from huasheng.api.common import BaseAPI
from huasheng.constants import ExchangeType, Routes
from huasheng.models.account import FundJourItem, HoldPosition, MarginFundInfo
from huasheng.models.common import extract_dict, extract_list


class AccountAPI(BaseAPI):
    """Account funds, holdings, and cash flow endpoints."""

    def query_margin_fund_info(
        self,
        exchange_type: str | ExchangeType,
    ) -> MarginFundInfo:
        """Query account balances and buying power (`POST /trade/TradeQueryMarginFundInfo`)."""
        raw = self._post(
            Routes.TRADE_QUERY_MARGIN_FUND_INFO,
            {"exchangeType": str(exchange_type)},
        )
        return MarginFundInfo.model_validate(extract_dict(raw))

    def query_holds_list(
        self,
        exchange_type: str | ExchangeType | None = None,
    ) -> list[HoldPosition]:
        """Query held stock/option positions (`POST /trade/TradeQueryHoldsList`).

        Note: The live Huasheng Gateway requires `exchangeType` (`K`, `P`, `t`, `v`);
        omitting it returns upstream error `2001`.
        """
        params = {"exchangeType": str(exchange_type)} if exchange_type is not None else {}
        raw = self._post(Routes.TRADE_QUERY_HOLDS_LIST, params)
        has_holds_key = isinstance(raw, dict) and (
            "holdsList" in raw
            or (isinstance(raw.get("data"), dict) and "holdsList" in raw["data"])
        )
        items = extract_list(raw, key="holdsList") if has_holds_key else extract_list(raw)
        return [HoldPosition.model_validate(item) for item in items]

    def query_real_fund_jour_list(
        self,
        exchange_type: str | ExchangeType,
        query_count: int = 20,
        query_param_str: str = "0",
    ) -> list[FundJourItem]:
        """Query today's cash flow journal page (`POST /trade/TradeQueryRealFundJourList`)."""
        raw = self._post(
            Routes.TRADE_QUERY_REAL_FUND_JOUR_LIST,
            {
                "exchangeType": str(exchange_type),
                "queryCount": int(query_count),
                "queryParamStr": str(query_param_str),
            },
        )
        return [FundJourItem.model_validate(item) for item in extract_list(raw)]

    def iter_real_fund_jour_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> Iterator[FundJourItem]:
        """Iterate across all pages of today's cash flow journal via cursor pagination."""
        cursor = "0"
        seen_cursors: set[str] = {cursor}
        for _ in range(max_pages):
            page = self.query_real_fund_jour_list(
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

    def query_all_real_fund_jour_list(
        self,
        exchange_type: str | ExchangeType,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> list[FundJourItem]:
        """Fetch all pages of today's cash flow journal."""
        return list(
            self.iter_real_fund_jour_list(
                exchange_type,
                query_count=query_count,
                max_pages=max_pages,
            )
        )

    def query_history_fund_jour_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        query_count: int = 20,
        query_param_str: str = "0",
    ) -> list[FundJourItem]:
        """Query historical cash flow journal page (`POST /trade/TradeQueryHistoryFundJourList`)."""
        raw = self._post(
            Routes.TRADE_QUERY_HISTORY_FUND_JOUR_LIST,
            {
                "exchangeType": str(exchange_type),
                "startDate": start_date,
                "endDate": end_date,
                "queryCount": int(query_count),
                "queryParamStr": str(query_param_str),
            },
        )
        return [FundJourItem.model_validate(item) for item in extract_list(raw)]

    def iter_history_fund_jour_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> Iterator[FundJourItem]:
        """Iterate across all pages of historical cash flow journal via cursor pagination."""
        cursor = "0"
        seen_cursors: set[str] = {cursor}
        for _ in range(max_pages):
            page = self.query_history_fund_jour_list(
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

    def query_all_history_fund_jour_list(
        self,
        exchange_type: str | ExchangeType,
        start_date: str,
        end_date: str,
        *,
        query_count: int = 20,
        max_pages: int = 100,
    ) -> list[FundJourItem]:
        """Fetch all pages of historical cash flow journal."""
        return list(
            self.iter_history_fund_jour_list(
                exchange_type,
                start_date,
                end_date,
                query_count=query_count,
                max_pages=max_pages,
            )
        )


__all__ = ["AccountAPI"]
