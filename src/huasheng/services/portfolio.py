"""High-level portfolio, open orders, and execution aggregation service."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from huasheng.api.account import AccountAPI
from huasheng.api.common import CommonAPI
from huasheng.api.orders import OrdersAPI
from huasheng.constants import OPEN_ENTRUST_STATUSES, ExchangeType, RateType, Routes
from huasheng.errors import ValidationError
from huasheng.models.account import HoldPosition, MarginFundInfo
from huasheng.models.common import HuashengModel, extract_dict
from huasheng.models.orders import DeliverItem, EntrustOrder
from huasheng.services.market import MarketService, QuoteItem
from huasheng.symbols import market_to_exchange_type, normalize_market, parse_symbol

_ALL_EQUITY_MARKETS: tuple[str, ...] = ("HK", "US", "SH", "SZ")

_MARKET_CURRENCY: dict[str, str] = {
    "HK": "HKD",
    "K": "HKD",
    "US": "USD",
    "P": "USD",
    "SH": "CNY",
    "t": "CNY",
    "T": "CNY",
    "SZ": "CNY",
    "v": "CNY",
    "V": "CNY",
}

_EXCHANGE_TO_MARKET: dict[str, str] = {
    ExchangeType.K.value: "HK",
    ExchangeType.P.value: "US",
    ExchangeType.T.value: "SH",
    ExchangeType.V.value: "SZ",
}


def normalize_currency(currency: str) -> str:
    """Normalize currency code to HKD, USD, or CNY."""
    cleaned = currency.strip().upper()
    if cleaned in ("CNH", "RMB"):
        return "CNY"
    if cleaned in ("HKD", "USD", "CNY"):
        return cleaned
    raise ValidationError(
        f"Unsupported currency '{currency}'",
        code="INVALID_CURRENCY",
        hint="Use HKD, USD, or CNY",
    )


def normalize_markets(markets: str | Sequence[str] | None) -> list[str]:
    """Normalize market selector (`None` / `'all'` / `'HK,US'` / `['HK', 'US']`) into list."""
    if markets is None:
        return list(_ALL_EQUITY_MARKETS)
    if isinstance(markets, str):
        raw_items = [part.strip() for part in markets.split(",") if part.strip()]
    else:
        raw_items = [str(part).strip() for part in markets if str(part).strip()]

    if not raw_items or any(item.lower() == "all" for item in raw_items):
        return list(_ALL_EQUITY_MARKETS)

    seen: set[str] = set()
    result: list[str] = []
    for item in raw_items:
        norm = normalize_market(item)
        if norm not in _ALL_EQUITY_MARKETS:
            raise ValidationError(
                f"Unsupported equity/option market '{item}'",
                code="INVALID_MARKET",
                hint="Use HK, US, SH, SZ, or all",
            )
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _extra_field(model: HuashengModel, *keys: str) -> Any:
    extra = model.model_extra or {}
    for key in keys:
        if key in extra and extra[key] not in (None, ""):
            return extra[key]
    return None


class MarketAccountSummary(HuashengModel):
    """Per-market cash and buying-power summary converted to base currency."""

    market: str
    exchange_type: str
    currency: str
    cash: float
    enable_balance: float
    frozen_balance: float
    fetch_balance: float
    buy_power: float | None = None
    fx_rate_to_base: float = 1.0
    cash_base: float = 0.0


class PortfolioPosition(HuashengModel):
    """Held position with market value and P&L recomputed from live `/hq/BasicQot`."""

    symbol: str
    stock_code: str
    stock_name: str | None = None
    market: str
    exchange_type: str
    currency: str
    quantity: float
    sellable_quantity: float
    cost_price: float
    live_price: float
    price_source: str = "live_quote"
    market_value: float
    cost_basis: float
    unrealized_pnl: float
    unrealized_pnl_pct: float
    fx_rate_to_base: float = 1.0
    market_value_base: float = 0.0
    cost_basis_base: float = 0.0
    unrealized_pnl_base: float = 0.0


class PortfolioSummary(HuashengModel):
    """Unified multi-market portfolio summary in `base_currency`."""

    base_currency: str
    markets: list[str]
    total_equity: float
    total_cash: float
    total_market_value: float
    total_cost_basis: float
    total_unrealized_pnl: float
    total_unrealized_pnl_pct: float
    positions: list[PortfolioPosition]
    accounts: list[MarketAccountSummary]
    fx_rates: dict[str, float]
    warnings: list[str] = []


class PortfolioService:
    """High-level portfolio valuation, open orders, and executions service."""

    def __init__(
        self,
        account_api: AccountAPI,
        orders_api: OrdersAPI,
        common_api: CommonAPI,
        market_service: MarketService,
    ) -> None:
        self._account = account_api
        self._orders = orders_api
        self._common = common_api
        self._market_service = market_service

    def _fetch_fx_to_base(
        self,
        base_currency: str,
        warnings: list[str],
    ) -> dict[str, float]:
        """Fetch FX conversion rates mapping each currency -> base_currency."""
        nested: dict[str, dict[str, str]] = {}
        raw_flat: dict[str, Any] = {}
        if type(self._common).query_rate_list is CommonAPI.query_rate_list:
            raw = self._common._post(
                Routes.HS_QUERY_RATE_LIST,
                {"rateType": RateType.EXCHANGE.value},
            )
            raw_flat = extract_dict(raw)
        else:
            nested = self._common.query_rate_list(RateType.EXCHANGE)

        # Build pairwise lookup (from_ccy, to_ccy) -> rate
        pair_rates: dict[tuple[str, str], float] = {
            ("HKD", "HKD"): 1.0,
            ("USD", "USD"): 1.0,
            ("CNY", "CNY"): 1.0,
        }

        for src_ccy, quotes in nested.items():
            src = "CNY" if src_ccy.upper() in ("CNH", "RMB") else src_ccy.upper()
            for dst_ccy, val in quotes.items():
                dst = "CNY" if dst_ccy.upper() in ("CNH", "RMB") else dst_ccy.upper()
                rate_f = _to_float(val, 0.0)
                if rate_f > 0:
                    pair_rates[(src, dst)] = rate_f
                    pair_rates.setdefault((dst, src), 1.0 / rate_f)

        # Handle flat Gateway shape: {"usdRate": "7.8", "hkdRate": "1.0", "cnyRate": "1.08"}
        if raw_flat:
            to_hkd: dict[str, float] = {"HKD": 1.0}
            for key, ccy in (
                ("hkdRate", "HKD"),
                ("usdRate", "USD"),
                ("cnyRate", "CNY"),
                ("cnhRate", "CNY"),
            ):
                rate_val = _to_float(raw_flat.get(key), 0.0)
                if rate_val > 0:
                    to_hkd[ccy] = rate_val
            for src, src_hkd in to_hkd.items():
                for dst, dst_hkd in to_hkd.items():
                    if dst_hkd > 0:
                        pair_rates.setdefault((src, dst), src_hkd / dst_hkd)
            # Also handle nested dicts if raw_flat had mixed values
            for k, v in raw_flat.items():
                if isinstance(v, dict):
                    src = "CNY" if k.upper() in ("CNH", "RMB") else k.upper()
                    for dst_k, dst_v in v.items():
                        dst = "CNY" if dst_k.upper() in ("CNH", "RMB") else dst_k.upper()
                        rate_f = _to_float(dst_v, 0.0)
                        if rate_f > 0:
                            pair_rates[(src, dst)] = rate_f
                            pair_rates.setdefault((dst, src), 1.0 / rate_f)

        result: dict[str, float] = {}
        for ccy in ("HKD", "USD", "CNY"):
            if (ccy, base_currency) in pair_rates:
                result[ccy] = round(pair_rates[(ccy, base_currency)], 6)
            elif (ccy, "HKD") in pair_rates and ("HKD", base_currency) in pair_rates:
                hkd_to_base = pair_rates[("HKD", base_currency)]
                result[ccy] = round(pair_rates[(ccy, "HKD")] * hkd_to_base, 6)
            else:
                warnings.append(
                    f"Missing FX rate {ccy}->{base_currency}; using 1.0 fallback"
                )
                result[ccy] = 1.0
        return result

    def _collect_positions(self, market_list: list[str]) -> list[tuple[str, HoldPosition]]:
        """Query holds across selected markets and deduplicate."""
        raw_pairs: list[tuple[str, HoldPosition]] = []
        if set(market_list) == set(_ALL_EQUITY_MARKETS):
            for pos in self._account.query_holds_list():
                ex = pos.exchange_type or ExchangeType.K.value
                mkt = _EXCHANGE_TO_MARKET.get(ex, "HK")
                if mkt in market_list:
                    raw_pairs.append((mkt, pos))
        else:
            for mkt in market_list:
                ex = market_to_exchange_type(mkt)
                for pos in self._account.query_holds_list(ex):
                    if pos.exchange_type and pos.exchange_type != ex:
                        continue
                    raw_pairs.append((mkt, pos))

        deduped: list[tuple[str, HoldPosition]] = []
        seen: set[tuple[str, str]] = set()
        for mkt, pos in raw_pairs:
            key = (mkt, pos.stock_code.strip().upper())
            if key in seen:
                continue
            seen.add(key)
            deduped.append((mkt, pos))
        return deduped

    def _summarize_account(
        self,
        market: str,
        ex: str,
        fund: MarginFundInfo,
        fx_rates: dict[str, float],
    ) -> MarketAccountSummary:
        raw_ccy = _extra_field(fund, "currency")
        ccy = normalize_currency(str(raw_ccy)) if raw_ccy else _MARKET_CURRENCY[market]
        enable = _to_float(fund.enable_balance)
        frozen = _to_float(fund.frozen_balance)
        on_hold = _to_float(fund.cash_on_hold)
        fetch = _to_float(fund.fetch_balance)
        asset_raw = fund.asset_balance or _extra_field(fund, "asset")

        # Cash = available + frozen + cash on hold; fallback to assetBalance if cash fields absent
        if fund.enable_balance is not None or fund.frozen_balance is not None:
            cash = enable + frozen + on_hold
        else:
            cash = _to_float(asset_raw)

        bp_val = _to_float(fund.buy_power) if fund.buy_power is not None else None
        rate = fx_rates.get(ccy, 1.0)

        return MarketAccountSummary(
            market=market,
            exchange_type=ex,
            currency=ccy,
            cash=round(cash, 4),
            enable_balance=round(enable, 4),
            frozen_balance=round(frozen, 4),
            fetch_balance=round(fetch, 4),
            buy_power=bp_val,
            fx_rate_to_base=rate,
            cash_base=round(cash * rate, 4),
        )

    def portfolio_summary(
        self,
        markets: str | Sequence[str] | None = None,
        base_currency: str = "HKD",
    ) -> PortfolioSummary:
        """Aggregate multi-market funds and holdings with live-quote recomputed P&L."""
        market_list = normalize_markets(markets)
        base_ccy = normalize_currency(base_currency)
        warnings: list[str] = []

        fx_rates = self._fetch_fx_to_base(base_ccy, warnings)

        accounts: list[MarketAccountSummary] = []
        for mkt in market_list:
            ex = market_to_exchange_type(mkt)
            fund = self._account.query_margin_fund_info(ex)
            accounts.append(self._summarize_account(mkt, ex, fund, fx_rates))

        raw_positions = self._collect_positions(market_list)

        resolved_entries: list[tuple[str, HoldPosition, str, str]] = []
        quote_symbols: list[str] = []
        seen_quote_syms: set[str] = set()
        for mkt, pos in raw_positions:
            resolved = parse_symbol(pos.stock_code, market=mkt)
            pos_ccy_raw = _extra_field(pos, "currency")
            pos_ccy = normalize_currency(str(pos_ccy_raw)) if pos_ccy_raw else _MARKET_CURRENCY[mkt]
            resolved_entries.append((mkt, pos, resolved.canonical, pos_ccy))
            if resolved.canonical not in seen_quote_syms:
                seen_quote_syms.add(resolved.canonical)
                quote_symbols.append(resolved.canonical)

        quotes_by_symbol: dict[str, QuoteItem] = {}
        if quote_symbols:
            for item in self._market_service.quotes(quote_symbols):
                if item.symbol:
                    quotes_by_symbol[item.symbol.upper()] = item
                if item.security is not None:
                    quotes_by_symbol.setdefault(item.security.code.upper(), item)

        positions: list[PortfolioPosition] = []
        for mkt, pos, canonical, pos_ccy in resolved_entries:
            ex = pos.exchange_type or market_to_exchange_type(mkt)
            qty = _to_float(pos.current_amount)
            sellable_qty = _to_float(pos.enable_amount)
            cost_price = _to_float(pos.cost_price)
            if cost_price <= 0:
                cost_price = _to_float(pos.keep_cost_price)

            qot = quotes_by_symbol.get(canonical.upper()) or quotes_by_symbol.get(
                pos.stock_code.strip().upper()
            )
            if qot is not None and qot.last_price > 0:
                live_price = qot.last_price
                price_source = "live_quote"
            elif cost_price > 0:
                live_price = cost_price
                price_source = "cost_fallback"
                warnings.append(
                    f"Live quote unavailable for {canonical}; using costPrice {cost_price}"
                )
            else:
                live_price = 0.0
                price_source = "unavailable"
                warnings.append(f"Live quote and costPrice unavailable for {canonical}")

            market_value = round(qty * live_price, 4)
            cost_basis = round(qty * cost_price, 4)
            if live_price > 0 and cost_price > 0:
                unrealized_pnl = round((live_price - cost_price) * qty, 4)
                unrealized_pnl_pct = round(((live_price - cost_price) / cost_price) * 100.0, 4)
            else:
                unrealized_pnl = 0.0
                unrealized_pnl_pct = 0.0

            rate = fx_rates.get(pos_ccy, 1.0)
            positions.append(
                PortfolioPosition(
                    symbol=canonical,
                    stock_code=pos.stock_code,
                    stock_name=pos.stock_name,
                    market=mkt,
                    exchange_type=ex,
                    currency=pos_ccy,
                    quantity=qty,
                    sellable_quantity=sellable_qty,
                    cost_price=cost_price,
                    live_price=live_price,
                    price_source=price_source,
                    market_value=market_value,
                    cost_basis=cost_basis,
                    unrealized_pnl=unrealized_pnl,
                    unrealized_pnl_pct=unrealized_pnl_pct,
                    fx_rate_to_base=rate,
                    market_value_base=round(market_value * rate, 4),
                    cost_basis_base=round(cost_basis * rate, 4),
                    unrealized_pnl_base=round(unrealized_pnl * rate, 4),
                )
            )

        total_cash = round(sum(a.cash_base for a in accounts), 4)
        total_mv = round(sum(p.market_value_base for p in positions), 4)
        total_cost = round(sum(p.cost_basis_base for p in positions), 4)
        total_pnl = round(sum(p.unrealized_pnl_base for p in positions), 4)
        total_pnl_pct = round((total_pnl / total_cost) * 100.0, 4) if total_cost > 0 else 0.0
        total_equity = round(total_cash + total_mv, 4)

        return PortfolioSummary(
            base_currency=base_ccy,
            markets=market_list,
            total_equity=total_equity,
            total_cash=total_cash,
            total_market_value=total_mv,
            total_cost_basis=total_cost,
            total_unrealized_pnl=total_pnl,
            total_unrealized_pnl_pct=total_pnl_pct,
            positions=positions,
            accounts=accounts,
            fx_rates=fx_rates,
            warnings=warnings,
        )

    def all_open_orders(
        self,
        markets: str | Sequence[str] | None = None,
    ) -> list[EntrustOrder]:
        """Fetch all open working orders across selected markets with auto-pagination."""
        market_list = normalize_markets(markets)
        open_orders: list[EntrustOrder] = []
        seen: set[tuple[str, str]] = set()

        for mkt in market_list:
            ex = market_to_exchange_type(mkt)
            for order in self._orders.query_all_real_entrust_list(ex):
                if order.exchange_type and order.exchange_type != ex:
                    continue
                status_val = order.status or _extra_field(order, "entrustStatus")
                if status_val is not None:
                    is_open = status_val in OPEN_ENTRUST_STATUSES
                elif order.can_be_canceled is not None:
                    is_open = order.can_be_canceled == 1
                else:
                    is_open = True
                if not is_open:
                    continue
                oid = str(order.entrust_id or "")
                dedup_key = (order.exchange_type or ex, oid)
                if oid and dedup_key in seen:
                    continue
                if oid:
                    seen.add(dedup_key)
                open_orders.append(order)

        return open_orders

    def executions(
        self,
        market: str | Sequence[str] | None = "all",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[DeliverItem]:
        """Fetch today's or historical executions across markets with auto-pagination."""
        if (start_date is None) != (end_date is None):
            raise ValidationError(
                "Both start_date and end_date are required for historical executions",
                code="INVALID_DATE_RANGE",
            )

        market_list = normalize_markets(market)
        items: list[DeliverItem] = []
        seen: set[tuple[str, str, str]] = set()

        for mkt in market_list:
            ex = market_to_exchange_type(mkt)
            if start_date is not None and end_date is not None:
                batch = self._orders.query_all_history_deliver_list(ex, start_date, end_date)
            else:
                batch = self._orders.query_all_real_deliver_list(ex)

            for item in batch:
                if item.exchange_type and item.exchange_type != ex:
                    continue
                biz_no = str(_extra_field(item, "businessNo", "matchNo") or "")
                oid = str(item.entrust_id or "")
                dedup_key = (item.exchange_type or ex, oid, biz_no)
                if (oid or biz_no) and dedup_key in seen:
                    continue
                if oid or biz_no:
                    seen.add(dedup_key)
                items.append(item)

        return items


__all__ = [
    "MarketAccountSummary",
    "PortfolioPosition",
    "PortfolioService",
    "PortfolioSummary",
    "normalize_currency",
    "normalize_markets",
]
