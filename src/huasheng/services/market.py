"""High-level market data service with symbol normalization, batching, and auto-subscribe."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from huasheng.api.market import MarketAPI
from huasheng.config import HuashengConfig
from huasheng.constants import (
    CycType,
    DepthBookType,
    Direction,
    ExRightFlag,
    HQSubscribeTopicId,
    MktTmType,
    OptionPriceFlag,
    OptionType,
)
from huasheng.errors import GatewayError, UpstreamError, ValidationError
from huasheng.models.common import SuccessResult
from huasheng.models.market import (
    BasicQot,
    BrokerQueue,
    KlineData,
    OrderBook,
    TickerData,
    TimeShareData,
)
from huasheng.symbols import ResolvedSymbol, parse_symbol

_MAX_SUBSCRIBE_BATCH = 200

_PERIOD_MAP: dict[str, CycType] = {
    "1m": CycType.MINUTE1,
    "3m": CycType.MINUTE3,
    "5m": CycType.MINUTE5,
    "15m": CycType.MINUTE15,
    "30m": CycType.MINUTE30,
    "60m": CycType.MINUTE60,
    "1h": CycType.MINUTE60,
    "120m": CycType.MINUTE120,
    "2h": CycType.MINUTE120,
    "day": CycType.DAY,
    "1d": CycType.DAY,
    "5d": CycType.DAY5,
    "week": CycType.WEEK,
    "1w": CycType.WEEK,
    "month": CycType.MONTH,
    "1mo": CycType.MONTH,
    "quarter": CycType.QUARTER,
    "year": CycType.YEAR,
}

_ADJUST_MAP: dict[str, ExRightFlag] = {
    "none": ExRightFlag.BFQ,
    "bfq": ExRightFlag.BFQ,
    "qfq": ExRightFlag.QFQ,
    "hfq": ExRightFlag.HFQ,
}

_DIRECTION_MAP: dict[str, Direction] = {
    "left": Direction.QUERY_LEFT,
    "right": Direction.QUERY_RIGHT,
}

_DEPTH_BOOK_MAP: dict[str, DepthBookType] = {
    "default": DepthBookType.DEFAULT,
    "totalview": DepthBookType.TOTAL_VIEW,
    "total_view": DepthBookType.TOTAL_VIEW,
    "arca": DepthBookType.ARCA_BOOK,
    "arca_book": DepthBookType.ARCA_BOOK,
}


class QuoteItem(BasicQot):
    """Enriched BasicQot with canonical symbol, market, and computed price change."""

    symbol: str = ""
    market: str = ""
    change: float = 0.0
    change_pct: float = 0.0
    price_source: str = "live_quote"


@dataclass
class QuoteBatchResult:
    """Structured result of a batched quote query preserving partial matches and errors."""

    items: list[QuoteItem]
    requested_symbols: list[str]
    missing_symbols: list[str] = field(default_factory=list)
    subscribe_errors: list[UpstreamError | GatewayError] = field(default_factory=list)
    query_errors: list[UpstreamError | GatewayError] = field(default_factory=list)

    @property
    def primary_error(self) -> UpstreamError | GatewayError | None:
        if self.query_errors:
            return self.query_errors[0]
        if self.subscribe_errors:
            return self.subscribe_errors[0]
        return None

    @property
    def has_channel_failure(self) -> bool:
        return self.primary_error is not None and bool(
            self.query_errors or self.missing_symbols or not self.items
        )

    @property
    def degraded(self) -> bool:
        return bool(self.missing_symbols or self.has_channel_failure)

    def build_error(self) -> UpstreamError | GatewayError | None:
        """Return primary_error enriched with partial/missing symbol context."""
        err = self.primary_error
        if err is None:
            return None
        details = dict(err.details)
        if self.missing_symbols:
            details["missing_symbols"] = list(self.missing_symbols)
        if self.items:
            details["returned_symbols"] = [
                item.symbol for item in self.items if item.symbol
            ]
            details["partial"] = True
        err.details = details
        return err


def resolve_mkt_tm_type(
    resolved: ResolvedSymbol,
    session: str | int | MktTmType | None = None,
) -> int:
    """Resolve market session string/enum into Huasheng `mktTmType` integer."""
    if session is None or session == "":
        return int(resolved.default_mkt_tm_type)
    if isinstance(session, (int, MktTmType)) and not isinstance(session, bool):
        return int(session)

    cleaned = str(session).strip().lower()
    if cleaned in ("hk", "ashare", "cn"):
        return int(MktTmType.HK_ASHARE)
    if cleaned in ("regular", "mid"):
        return (
            int(MktTmType.HK_ASHARE)
            if resolved.market in ("HK", "SH", "SZ")
            else int(MktTmType.MID_SESSION)
        )
    if cleaned in ("pre", "pre_market"):
        return int(MktTmType.PRE_MARKET)
    if cleaned in ("post", "after", "after_hours"):
        return int(MktTmType.AFTER_HOURS)
    if cleaned == "overnight":
        return int(MktTmType.OVERNIGHT)

    try:
        return int(cleaned)
    except ValueError as exc:
        raise ValidationError(
            f"Unsupported market session '{session}'",
            code="INVALID_SESSION",
            hint="Use regular, pre, post, overnight, or hk",
        ) from exc


def compute_quote_item(qot: BasicQot, resolved: ResolvedSymbol | None = None) -> QuoteItem:
    """Enrich a BasicQot with canonical symbol, market, change, and change_pct."""
    if qot.last_close_price > 0 and qot.last_price > 0:
        change = round(qot.last_price - qot.last_close_price, 6)
        change_pct = round((change / qot.last_close_price) * 100.0, 4)
    else:
        change = 0.0
        change_pct = 0.0

    symbol = (
        resolved.canonical
        if resolved is not None
        else (qot.security.code if qot.security else "")
    )
    market = resolved.market if resolved is not None else ""

    payload = qot.model_dump(by_alias=False)
    payload["symbol"] = symbol
    payload["market"] = market
    payload["change"] = change
    payload["change_pct"] = change_pct
    return QuoteItem.model_validate(payload)


def _chunked(seq: Sequence[ResolvedSymbol], size: int) -> list[list[ResolvedSymbol]]:
    return [list(seq[i : i + size]) for i in range(0, len(seq), size)]


def _pop_unmatched(
    bucket: list[tuple[int, ResolvedSymbol]] | None,
    matched_indices: dict[int, QuoteItem],
) -> tuple[int, ResolvedSymbol] | None:
    while bucket:
        candidate = bucket.pop(0)
        if candidate[0] not in matched_indices:
            return candidate
    return None


class MarketService:
    """Ergonomic market data service over `MarketAPI`."""

    def __init__(
        self,
        market_api: MarketAPI,
        config: HuashengConfig | None = None,
    ) -> None:
        self._market = market_api
        self._config = config or market_api._transport.config

    def _should_auto_sub(self, auto_subscribe: bool | None) -> bool:
        return self._config.auto_subscribe if auto_subscribe is None else auto_subscribe

    def quotes_batch(
        self,
        symbols: Sequence[str],
        *,
        session: str | int | MktTmType | None = None,
        delay: bool = False,
        auto_subscribe: bool | None = None,
    ) -> QuoteBatchResult:
        """Fetch batched real-time quotes while preserving partial matches and channel errors."""
        if not symbols:
            raise ValidationError("At least one symbol is required", code="MISSING_SYMBOLS")

        resolved_list = [parse_symbol(sym) for sym in symbols]
        requested_symbols = [res.canonical for res in resolved_list]
        grouped: dict[int, list[tuple[int, ResolvedSymbol]]] = defaultdict(list)
        for idx, res in enumerate(resolved_list):
            mkt_tm = resolve_mkt_tm_type(res, session)
            grouped[mkt_tm].append((idx, res))

        eff_auto_sub = self._should_auto_sub(auto_subscribe)
        delay_flag = "1" if delay else ""

        indexed_results: dict[int, QuoteItem] = {}
        fallback_items: list[QuoteItem] = []
        subscribe_errors: list[UpstreamError | GatewayError] = []
        query_errors: list[UpstreamError | GatewayError] = []

        for mkt_tm, pairs in grouped.items():
            group_symbols = [pair[1] for pair in pairs]
            group_subscribe_error: UpstreamError | GatewayError | None = None
            if eff_auto_sub:
                topic = (
                    HQSubscribeTopicId.BASIC_QOT_OVERNIGHT
                    if mkt_tm == int(MktTmType.OVERNIGHT)
                    else HQSubscribeTopicId.BASIC_QOT
                )
                for chunk in _chunked(group_symbols, _MAX_SUBSCRIBE_BATCH):
                    try:
                        self._market.subscribe(topic, chunk)
                    except (UpstreamError, GatewayError) as exc:
                        if isinstance(exc, GatewayError) and exc.subtype == "connect_failed":
                            raise
                        group_subscribe_error = exc
                        break

            returned: list[BasicQot] = []
            group_query_error: UpstreamError | GatewayError | None = None
            for chunk in _chunked(group_symbols, _MAX_SUBSCRIBE_BATCH):
                try:
                    returned.extend(
                        self._market.query_basic_qot(
                            chunk,
                            need_delay_flag=delay_flag,
                            mkt_tm_type=mkt_tm,
                        )
                    )
                except (UpstreamError, GatewayError) as exc:
                    if isinstance(exc, GatewayError) and exc.subtype == "connect_failed":
                        raise
                    group_query_error = exc
                    break

            by_key: dict[tuple[int, str], list[tuple[int, ResolvedSymbol]]] = defaultdict(list)
            by_code: dict[str, list[tuple[int, ResolvedSymbol]]] = defaultdict(list)
            for idx, res in pairs:
                by_key[(res.data_type, res.wire_code.upper())].append((idx, res))
                by_code[res.wire_code.upper()].append((idx, res))

            for qot in returned:
                matched_pair: tuple[int, ResolvedSymbol] | None = None
                if qot.security is not None:
                    key = (int(qot.security.data_type), qot.security.code.upper())
                    matched_pair = _pop_unmatched(by_key.get(key), indexed_results)
                    if matched_pair is None:
                        matched_pair = _pop_unmatched(
                            by_code.get(qot.security.code.upper()),
                            indexed_results,
                        )

                if matched_pair is None and len(pairs) == 1 and pairs[0][0] not in indexed_results:
                    matched_pair = pairs[0]

                if matched_pair is not None:
                    idx, res = matched_pair
                    indexed_results[idx] = compute_quote_item(qot, res)
                else:
                    fallback_items.append(compute_quote_item(qot))

            group_matched_canonicals = {
                indexed_results[idx].symbol.upper()
                for idx, _ in pairs
                if idx in indexed_results and indexed_results[idx].symbol
            }
            group_missing = [
                res.canonical
                for idx, res in pairs
                if idx not in indexed_results
                and res.canonical.upper() not in group_matched_canonicals
            ]

            if group_query_error is not None:
                query_errors.append(group_query_error)
            if group_subscribe_error is not None and (group_missing or not returned):
                subscribe_errors.append(group_subscribe_error)

        matched_all_canonicals = {
            item.symbol.upper() for item in indexed_results.values() if item.symbol
        }
        missing_symbols: list[str] = []
        seen_missing: set[str] = set()
        for idx, res in enumerate(resolved_list):
            canon_upper = res.canonical.upper()
            if idx in indexed_results or canon_upper in matched_all_canonicals:
                continue
            if canon_upper not in seen_missing:
                seen_missing.add(canon_upper)
                missing_symbols.append(res.canonical)

        ordered = [indexed_results[i] for i in sorted(indexed_results)]
        ordered.extend(fallback_items)
        return QuoteBatchResult(
            items=ordered,
            requested_symbols=requested_symbols,
            missing_symbols=missing_symbols,
            subscribe_errors=subscribe_errors,
            query_errors=query_errors,
        )

    def quotes(
        self,
        symbols: Sequence[str],
        *,
        session: str | int | MktTmType | None = None,
        delay: bool = False,
        auto_subscribe: bool | None = None,
    ) -> list[QuoteItem]:
        """Fetch batched real-time quotes for canonical symbols with optional auto-subscribe."""
        batch = self.quotes_batch(
            symbols,
            session=session,
            delay=delay,
            auto_subscribe=auto_subscribe,
        )
        if batch.has_channel_failure:
            err = batch.build_error()
            if err is not None:
                raise err
        return batch.items

    def quote(
        self,
        symbol: str,
        *,
        session: str | int | MktTmType | None = None,
        delay: bool = False,
        auto_subscribe: bool | None = None,
    ) -> QuoteItem:
        """Fetch real-time quote for a single symbol."""
        items = self.quotes(
            [symbol],
            session=session,
            delay=delay,
            auto_subscribe=auto_subscribe,
        )
        if not items:
            raise ValidationError(
                f"No quote data returned for '{symbol}'",
                code="QUOTE_UNAVAILABLE",
                details={"symbol": symbol},
            )
        return items[0]

    def order_book(
        self,
        symbol: str,
        *,
        session: str | int | MktTmType | None = None,
        depth_book_type: str | int | DepthBookType | None = None,
        auto_subscribe: bool | None = None,
    ) -> OrderBook:
        """Fetch level-2 order book for a symbol with optional auto-subscribe."""
        resolved = parse_symbol(symbol)
        mkt_tm = resolve_mkt_tm_type(resolved, session)

        book_enum: int | None = None
        if depth_book_type is not None:
            if isinstance(depth_book_type, (int, DepthBookType)) and not isinstance(
                depth_book_type, bool
            ):
                book_enum = int(depth_book_type)
            else:
                key = str(depth_book_type).strip().lower()
                if key not in _DEPTH_BOOK_MAP:
                    raise ValidationError(
                        f"Unsupported depth book type '{depth_book_type}'",
                        code="INVALID_DEPTH_BOOK",
                        hint="Use default, totalview, or arca",
                    )
                book_enum = int(_DEPTH_BOOK_MAP[key])

        if self._should_auto_sub(auto_subscribe):
            if mkt_tm == int(MktTmType.OVERNIGHT):
                topic = HQSubscribeTopicId.ORDER_BOOK_OVERNIGHT
            elif book_enum == int(DepthBookType.TOTAL_VIEW):
                topic = HQSubscribeTopicId.TOTALVIEW_BOOK
            elif book_enum == int(DepthBookType.ARCA_BOOK):
                topic = HQSubscribeTopicId.ARCA_BOOK
            else:
                topic = HQSubscribeTopicId.ORDER_BOOK
            self._market.subscribe(topic, [resolved])

        return self._market.query_order_book(
            resolved,
            mkt_tm_type=mkt_tm,
            depth_book_type=book_enum,
        )

    def kline(
        self,
        symbol: str,
        *,
        period: str | int | CycType = "day",
        start_date: str | None = None,
        limit: int = 30,
        adjust: str | int | ExRightFlag = "qfq",
        direction: str | int | Direction = "left",
    ) -> KlineData:
        """Fetch historical OHLCV candlestick bars."""
        if limit < 1 or limit > 1500:
            raise ValidationError(
                f"K-line limit must be between 1 and 1500, got {limit}",
                code="INVALID_LIMIT",
            )
        resolved = parse_symbol(symbol)

        if isinstance(period, (int, CycType)) and not isinstance(period, bool):
            cyc = int(period)
        else:
            p_key = str(period).strip().lower()
            if p_key not in _PERIOD_MAP:
                raise ValidationError(
                    f"Unsupported kline period '{period}'",
                    code="INVALID_PERIOD",
                    hint=(
                        "Use 1m, 3m, 5m, 15m, 30m, 60m, 120m, day, 5d, week, month, quarter, year"
                    ),
                )
            cyc = int(_PERIOD_MAP[p_key])

        if isinstance(adjust, (int, ExRightFlag)) and not isinstance(adjust, bool):
            ex_flag = int(adjust)
        else:
            a_key = str(adjust).strip().lower()
            if a_key not in _ADJUST_MAP:
                raise ValidationError(
                    f"Unsupported adjust mode '{adjust}'",
                    code="INVALID_ADJUST",
                    hint="Use qfq, hfq, or none",
                )
            ex_flag = int(_ADJUST_MAP[a_key])

        if isinstance(direction, (int, Direction)) and not isinstance(direction, bool):
            dir_val = int(direction)
        else:
            d_key = str(direction).strip().lower()
            if d_key not in _DIRECTION_MAP:
                raise ValidationError(
                    f"Unsupported kline direction '{direction}'",
                    code="INVALID_DIRECTION",
                    hint="Use left or right",
                )
            dir_val = int(_DIRECTION_MAP[d_key])

        eff_start = start_date if start_date is not None else datetime.now().strftime("%Y%m%d")
        return self._market.query_kline(
            resolved,
            start_date=eff_start,
            direction=dir_val,
            ex_right_flag=ex_flag,
            cyc_type=cyc,
            limit=limit,
        )

    def intraday(
        self,
        symbol: str,
        *,
        session: str | int | MktTmType | None = None,
    ) -> TimeShareData:
        """Fetch intraday time-share curve for a symbol."""
        resolved = parse_symbol(symbol)
        mkt_tm = resolve_mkt_tm_type(resolved, session)
        return self._market.query_time_share(resolved, mkt_tm_type=mkt_tm)

    def ticks(
        self,
        symbol: str,
        *,
        limit: int = 50,
        session: str | int | MktTmType | None = None,
        auto_subscribe: bool | None = None,
    ) -> TickerData:
        """Fetch recent tick-by-tick trades for a symbol."""
        if limit < 1 or limit > 1000:
            raise ValidationError(
                f"Ticks limit must be between 1 and 1000, got {limit}",
                code="INVALID_LIMIT",
            )
        resolved = parse_symbol(symbol)
        mkt_tm = resolve_mkt_tm_type(resolved, session)

        if self._should_auto_sub(auto_subscribe):
            if mkt_tm == int(MktTmType.PRE_MARKET):
                topic = HQSubscribeTopicId.TICKER_BF
            elif mkt_tm == int(MktTmType.AFTER_HOURS):
                topic = HQSubscribeTopicId.TICKER_AF
            elif mkt_tm == int(MktTmType.OVERNIGHT):
                topic = HQSubscribeTopicId.TICKER_OVERNIGHT
            else:
                topic = HQSubscribeTopicId.TICKER
            self._market.subscribe(topic, [resolved])

        return self._market.query_ticker(resolved, limit=limit, mkt_tm_type=mkt_tm)

    def broker(
        self,
        symbol: str,
        *,
        auto_subscribe: bool | None = None,
    ) -> BrokerQueue:
        """Fetch HK broker queue (HK symbols only)."""
        resolved = parse_symbol(symbol)
        if resolved.market != "HK":
            raise ValidationError(
                f"Broker queue is only supported for HK securities, got '{resolved.canonical}'",
                code="HK_ONLY",
                details={"symbol": resolved.canonical, "market": resolved.market},
            )
        if self._should_auto_sub(auto_subscribe):
            self._market.subscribe(HQSubscribeTopicId.BROKER, [resolved])
        return self._market.query_broker(resolved)

    def option_expire_dates(self, symbol: str) -> list[str]:
        """List US option expiration dates for an underlying symbol."""
        resolved = parse_symbol(symbol)
        if resolved.market != "US":
            raise ValidationError(
                f"US option chain is only supported for US symbols, got '{resolved.canonical}'",
                code="US_ONLY",
            )
        return self._market.query_us_option_chain_expire_date(resolved.wire_code)

    def option_chain(
        self,
        symbol: str,
        *,
        expire_date: str,
        moneyness: str | int | OptionPriceFlag | None = None,
        side: str | OptionType | None = None,
    ) -> list[str]:
        """Query US option contract codes for a given expiry."""
        resolved = parse_symbol(symbol)
        if resolved.market != "US":
            raise ValidationError(
                f"US option chain is only supported for US symbols, got '{resolved.canonical}'",
                code="US_ONLY",
            )

        flag_in_out: int | None = None
        if moneyness is not None:
            if isinstance(moneyness, (int, OptionPriceFlag)) and not isinstance(moneyness, bool):
                flag_in_out = int(moneyness)
            else:
                m_key = str(moneyness).strip().lower()
                if m_key in ("in", "itm", "1"):
                    flag_in_out = int(OptionPriceFlag.PRICE_IN)
                elif m_key in ("out", "otm", "2"):
                    flag_in_out = int(OptionPriceFlag.PRICE_OUT)
                else:
                    raise ValidationError(
                        f"Unsupported moneyness '{moneyness}'",
                        code="INVALID_MONEYNESS",
                        hint="Use 'in' or 'out'",
                    )

        opt_type: str | None = None
        if side is not None:
            s_key = str(side).strip().upper()
            if s_key in ("C", "CALL"):
                opt_type = OptionType.CALL.value
            elif s_key in ("P", "PUT"):
                opt_type = OptionType.PUT.value
            else:
                raise ValidationError(
                    f"Unsupported option side '{side}'",
                    code="INVALID_OPTION_SIDE",
                    hint="Use 'call' or 'put'",
                )

        return self._market.query_us_option_chain_code(
            resolved.wire_code,
            expire_date=expire_date,
            flag_in_out=flag_in_out,
            option_type=opt_type,
        )

    def overnight_codes(self) -> list[str]:
        """List US symbols supporting overnight trading."""
        return self._market.query_us_overnight_trade_codes()

    def subscribe(
        self,
        topic_id: int | HQSubscribeTopicId,
        symbols: Sequence[str],
    ) -> SuccessResult:
        """Subscribe to a push topic for canonical symbols."""
        resolved = [parse_symbol(sym) for sym in symbols]
        result = SuccessResult(success=True)
        for chunk in _chunked(resolved, _MAX_SUBSCRIBE_BATCH):
            result = self._market.subscribe(topic_id, chunk)
        return result

    def unsubscribe(
        self,
        topic_id: int | HQSubscribeTopicId,
        symbols: Sequence[str],
    ) -> SuccessResult:
        """Unsubscribe from a push topic for canonical symbols."""
        resolved = [parse_symbol(sym) for sym in symbols]
        result = SuccessResult(success=True)
        for chunk in _chunked(resolved, _MAX_SUBSCRIBE_BATCH):
            result = self._market.unsubscribe(topic_id, chunk)
        return result

    def to_dict_list(self, quotes: Sequence[QuoteItem]) -> list[dict[str, Any]]:
        """Serialize QuoteItems for CLI JSON output."""
        return [q.model_dump() for q in quotes]


__all__ = [
    "MarketService",
    "QuoteBatchResult",
    "QuoteItem",
    "compute_quote_item",
    "resolve_mkt_tm_type",
]
