"""Single source of truth for Huasheng OpenAPI order types, matrices, and validation rules."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from huasheng.constants import CondTrackType, EntrustBs, EntrustType, SessionType
from huasheng.errors import ValidationError
from huasheng.symbols import ResolvedSymbol, normalize_market

MAX_COND_VALID_DAYS = 100

CONDITIONAL_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.COND_STOP_PROFIT_POINT.value,
        EntrustType.COND_STOP_PROFIT_MARKET.value,
        EntrustType.COND_STOP_LOSS_POINT.value,
        EntrustType.COND_STOP_LOSS_MARKET.value,
        EntrustType.COND_TRACK_STOP_LOSS_POINT.value,
        EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
    }
)

TRAILING_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.COND_TRACK_STOP_LOSS_POINT.value,
        EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
    }
)

CONDITIONAL_MARKET_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.COND_STOP_PROFIT_MARKET.value,
        EntrustType.COND_STOP_LOSS_MARKET.value,
        EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
    }
)

TAKE_PROFIT_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.COND_STOP_PROFIT_POINT.value,
        EntrustType.COND_STOP_PROFIT_MARKET.value,
    }
)

STOP_LOSS_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.COND_STOP_LOSS_POINT.value,
        EntrustType.COND_STOP_LOSS_MARKET.value,
    }
)

ICEBERG_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.ICEBERG_MARKET.value,
        EntrustType.ICEBERG_LIMIT.value,
    }
)

MARKET_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.MARKET.value,
        EntrustType.ICEBERG_MARKET.value,
        EntrustType.HIDE_MARKET.value,
        EntrustType.COND_STOP_PROFIT_MARKET.value,
        EntrustType.COND_STOP_LOSS_MARKET.value,
        EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
    }
)

REGULAR_SESSION_TYPES: frozenset[str] = frozenset(
    {
        SessionType.GENERAL_ORDER_NO.value,
        SessionType.GENERAL_ORDER_YES.value,
    }
)

CONDITIONAL_SESSION_TYPES: frozenset[str] = frozenset(
    {
        SessionType.COND_ORDER_DEFAULT.value,
        SessionType.COND_ORDER_HK_DEFAULT_HIDDEN.value,
        SessionType.COND_ORDER_US_DEFAULT_BEFOREAFTER.value,
    }
)

VALID_COND_TRACK_REQUEST_TYPES: frozenset[str] = frozenset(
    {
        CondTrackType.PERCENTAGE.value,
        CondTrackType.PRICE.value,
    }
)

_SIDE_MAP: dict[str, EntrustBs] = {
    "1": EntrustBs.BUY,
    "buy": EntrustBs.BUY,
    "long-open": EntrustBs.BUY,
    "long_open": EntrustBs.BUY,
    "2": EntrustBs.SELL,
    "sell": EntrustBs.SELL,
    "long-close": EntrustBs.SELL,
    "long_close": EntrustBs.SELL,
    # Official Huasheng OpenAPI docs:
    # '3' = 空头平仓 (short close / buy-to-cover)
    # '4' = 空头开仓 (short open / sell-short)
    "3": EntrustBs.SHORT_SELL,
    "short-close": EntrustBs.SHORT_SELL,
    "short_close": EntrustBs.SHORT_SELL,
    "short-buy": EntrustBs.SHORT_SELL,
    "short_buy": EntrustBs.SHORT_SELL,
    "buy-to-cover": EntrustBs.SHORT_SELL,
    "buy_to_cover": EntrustBs.SHORT_SELL,
    "cover": EntrustBs.SHORT_SELL,
    "4": EntrustBs.SHORT_BUY,
    "short-open": EntrustBs.SHORT_BUY,
    "short_open": EntrustBs.SHORT_BUY,
    "short-sell": EntrustBs.SHORT_BUY,
    "short_sell": EntrustBs.SHORT_BUY,
    "sell-short": EntrustBs.SHORT_BUY,
    "sell_short": EntrustBs.SHORT_BUY,
    "short": EntrustBs.SHORT_BUY,
}

_SIDE_DISPLAY: dict[str, str] = {
    EntrustBs.BUY.value: "buy",
    EntrustBs.SELL.value: "sell",
    EntrustBs.SHORT_SELL.value: "short-close",
    EntrustBs.SHORT_BUY.value: "short-open",
}

_SESSION_DISPLAY: dict[str, str] = {
    SessionType.GENERAL_ORDER_NO.value: "regular",
    SessionType.GENERAL_ORDER_YES.value: "extended",
    SessionType.COND_ORDER_DEFAULT.value: "regular",
    SessionType.COND_ORDER_HK_DEFAULT_HIDDEN.value: "dark",
    SessionType.COND_ORDER_US_DEFAULT_BEFOREAFTER.value: "extended",
}

_TRACK_MAP: dict[str, str] = {
    "1": CondTrackType.PERCENTAGE.value,
    "pct": CondTrackType.PERCENTAGE.value,
    "percent": CondTrackType.PERCENTAGE.value,
    "percentage": CondTrackType.PERCENTAGE.value,
    "2": CondTrackType.PRICE.value,
    "spread": CondTrackType.PRICE.value,
    "diff": CondTrackType.PRICE.value,
    "delta": CondTrackType.PRICE.value,
    "price-spread": CondTrackType.PRICE.value,
    "price_spread": CondTrackType.PRICE.value,
    "3": CondTrackType.FIX_PRICE.value,
    "price": CondTrackType.FIX_PRICE.value,
    "fix-price": CondTrackType.FIX_PRICE.value,
    "fix_price": CondTrackType.FIX_PRICE.value,
    "fixed-price": CondTrackType.FIX_PRICE.value,
}

_LEGACY_US_MARKET_NOTE = (
    "Note: Official place-orders.html and Python SDK v2.3.0 list iceberg-limit (9) and "
    "hidden-limit (11) for US; codes 8 and 10 appear in Java SDK v2.3.0 and "
    "TradeQueryMaxAvailableAsset and may be rejected upstream depending on account/channel."
)


@dataclass(frozen=True, slots=True)
class OrderTypeSpec:
    """Metadata and validation constraints for one Huasheng `entrustType` code."""

    code: str
    canonical_alias: str
    aliases: tuple[str, ...]
    name_zh: str
    category: Literal["regular", "conditional"]
    markets: tuple[str, ...]
    supports_us_options: bool
    is_market_price: bool
    sessions_by_market: tuple[tuple[str, tuple[str, ...]], ...]
    requires_iceberg_size: bool = False
    requires_cond_track: bool = False
    legacy_warning: str | None = None
    notes: str = ""

    def sessions_for_market(self, market: str) -> tuple[str, ...]:
        for mkt, sessions in self.sessions_by_market:
            if mkt == market:
                return sessions
        return ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "canonical_alias": self.canonical_alias,
            "aliases": list(self.aliases),
            "name_zh": self.name_zh,
            "category": self.category,
            "markets": list(self.markets),
            "supports_us_options": self.supports_us_options,
            "is_market_price": self.is_market_price,
            "requires_iceberg_size": self.requires_iceberg_size,
            "requires_cond_track": self.requires_cond_track,
            "sessions_by_market": {mkt: list(sess) for mkt, sess in self.sessions_by_market},
            "valid_days_range": (
                [1, MAX_COND_VALID_DAYS] if self.category == "conditional" else None
            ),
            "cond_track_types": ["1", "2"] if self.requires_cond_track else [],
            "allowed_sides": (
                ["sell", "short-close"]
                if self.category == "conditional"
                else ["buy", "sell", "short-open", "short-close"]
            ),
            "legacy_warning": self.legacy_warning,
            "notes": self.notes,
        }


ORDER_TYPE_SPECS: dict[str, OrderTypeSpec] = {
    EntrustType.AUCTION_LIMIT.value: OrderTypeSpec(
        code=EntrustType.AUCTION_LIMIT.value,
        canonical_alias="auction-limit",
        aliases=("auction-limit", "auction_limit", "alo"),
        name_zh="竞价限价盘",
        category="regular",
        markets=("HK",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("HK", ("0",)),),
        notes="HK pre-open/closing auction session limit order (Day only).",
    ),
    EntrustType.AUCTION.value: OrderTypeSpec(
        code=EntrustType.AUCTION.value,
        canonical_alias="auction",
        aliases=("auction", "ao"),
        name_zh="竞价盘",
        category="regular",
        markets=("HK",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("HK", ("0",)),),
        notes="HK auction session order; official Java SDK requires a positive entrustPrice.",
    ),
    EntrustType.ENHANCED_LIMIT.value: OrderTypeSpec(
        code=EntrustType.ENHANCED_LIMIT.value,
        canonical_alias="enhanced-limit",
        aliases=("enhanced-limit", "enhanced_limit", "enhanced", "elo"),
        name_zh="增强限价盘",
        category="regular",
        markets=("HK",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("HK", ("0",)),),
        notes="HK continuous trading default enhanced limit order (matches up to 10 price queues).",
    ),
    EntrustType.LIMIT.value: OrderTypeSpec(
        code=EntrustType.LIMIT.value,
        canonical_alias="limit",
        aliases=("limit", "lo"),
        name_zh="限价盘",
        category="regular",
        markets=("HK", "US", "SH", "SZ"),
        supports_us_options=True,
        is_market_price=False,
        sessions_by_market=(
            ("HK", ("0",)),
            ("US", ("0", "1")),
            ("SH", ("0",)),
            ("SZ", ("0",)),
        ),
        notes=(
            "Day-only limit order across HK/US/SH/SZ and US options "
            "(extended session 1 supported for US equities only, not options)."
        ),
    ),
    EntrustType.SPECIAL_LIMIT.value: OrderTypeSpec(
        code=EntrustType.SPECIAL_LIMIT.value,
        canonical_alias="special-limit",
        aliases=("special-limit", "special_limit", "special", "slo"),
        name_zh="特别限价盘",
        category="regular",
        markets=("HK",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("HK", ("0",)),),
        notes="HK special limit order (no price queue match outside limit; unfilled cancelled).",
    ),
    EntrustType.MARKET.value: OrderTypeSpec(
        code=EntrustType.MARKET.value,
        canonical_alias="market",
        aliases=("market", "mo"),
        name_zh="市价盘",
        category="regular",
        markets=("US",),
        supports_us_options=True,
        is_market_price=True,
        sessions_by_market=(("US", ("0",)),),
        notes="US equity & US option regular-hours market order (not supported on HK/SH/SZ).",
    ),
    EntrustType.DARK.value: OrderTypeSpec(
        code=EntrustType.DARK.value,
        canonical_alias="dark",
        aliases=("dark", "dark-pool", "dark_pool", "grey"),
        name_zh="暗盘",
        category="regular",
        markets=("HK",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("HK", ("0",)),),
        notes="HK IPO grey-market / dark-pool limit order (use regular session 0).",
    ),
    EntrustType.ODD_LOT.value: OrderTypeSpec(
        code=EntrustType.ODD_LOT.value,
        canonical_alias="odd-lot",
        aliases=("odd-lot", "odd_lot", "odd"),
        name_zh="碎股盘",
        category="regular",
        markets=("HK",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("HK", ("0",)),),
        notes="HK odd-lot order (bypasses board lot-size multiple validation).",
    ),
    EntrustType.ICEBERG_MARKET.value: OrderTypeSpec(
        code=EntrustType.ICEBERG_MARKET.value,
        canonical_alias="iceberg-market",
        aliases=("iceberg-market", "iceberg_market"),
        name_zh="冰山市价单",
        category="regular",
        markets=("US",),
        supports_us_options=False,
        is_market_price=True,
        sessions_by_market=(("US", ("0",)),),
        requires_iceberg_size=True,
        legacy_warning=_LEGACY_US_MARKET_NOTE,
        notes="US equity iceberg market order; requires 0 < iceberg_display_size <= qty.",
    ),
    EntrustType.ICEBERG_LIMIT.value: OrderTypeSpec(
        code=EntrustType.ICEBERG_LIMIT.value,
        canonical_alias="iceberg-limit",
        aliases=("iceberg-limit", "iceberg_limit", "iceberg"),
        name_zh="冰山限价单",
        category="regular",
        markets=("US",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("US", ("0", "1")),),
        requires_iceberg_size=True,
        notes="US equity iceberg limit order; requires 0 < iceberg_display_size <= qty.",
    ),
    EntrustType.HIDE_MARKET.value: OrderTypeSpec(
        code=EntrustType.HIDE_MARKET.value,
        canonical_alias="hidden-market",
        aliases=("hidden-market", "hidden_market", "hide-market", "hide_market"),
        name_zh="隐藏市价单",
        category="regular",
        markets=("US",),
        supports_us_options=False,
        is_market_price=True,
        sessions_by_market=(("US", ("0",)),),
        legacy_warning=_LEGACY_US_MARKET_NOTE,
        notes="US equity hidden market order (regular hours only).",
    ),
    EntrustType.HIDE_LIMIT.value: OrderTypeSpec(
        code=EntrustType.HIDE_LIMIT.value,
        canonical_alias="hidden-limit",
        aliases=("hidden-limit", "hidden_limit", "hidden", "hide-limit", "hide_limit"),
        name_zh="隐藏限价单",
        category="regular",
        markets=("US",),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(("US", ("0", "1")),),
        notes="US equity hidden limit order (supports regular 0 or extended 1).",
    ),
    EntrustType.COND_STOP_PROFIT_POINT.value: OrderTypeSpec(
        code=EntrustType.COND_STOP_PROFIT_POINT.value,
        canonical_alias="take-profit-limit",
        aliases=(
            "take-profit-limit",
            "take_profit_limit",
            "stop-profit-limit",
            "stop_profit_limit",
            "tp-limit",
            "tp_limit",
        ),
        name_zh="止盈限价单",
        category="conditional",
        markets=("HK", "US"),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(
            ("HK", ("3", "5")),
            ("US", ("3", "7")),
        ),
        notes=(
            "Exit-only take-profit limit order (sell/short-close). "
            "Requires cond_value, valid_days (1-100), and positive limit price. "
            "Do NOT pass cond_track_type."
        ),
    ),
    EntrustType.COND_STOP_PROFIT_MARKET.value: OrderTypeSpec(
        code=EntrustType.COND_STOP_PROFIT_MARKET.value,
        canonical_alias="take-profit-market",
        aliases=(
            "take-profit-market",
            "take_profit_market",
            "stop-profit-market",
            "stop_profit_market",
            "tp-market",
            "tp_market",
        ),
        name_zh="止盈市价单",
        category="conditional",
        markets=("US",),
        supports_us_options=False,
        is_market_price=True,
        sessions_by_market=(("US", ("3",)),),
        notes=(
            "US equity exit-only take-profit market order (sell/short-close, session 3 only). "
            "Requires cond_value and valid_days (1-100); omit price and cond_track_type."
        ),
    ),
    EntrustType.COND_STOP_LOSS_POINT.value: OrderTypeSpec(
        code=EntrustType.COND_STOP_LOSS_POINT.value,
        canonical_alias="stop-loss-limit",
        aliases=(
            "stop-loss-limit",
            "stop_loss_limit",
            "stop-limit",
            "stop_limit",
            "sl-limit",
            "sl_limit",
        ),
        name_zh="止损限价单",
        category="conditional",
        markets=("HK", "US"),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(
            ("HK", ("3", "5")),
            ("US", ("3", "7")),
        ),
        notes=(
            "Exit-only stop-loss limit order (sell/short-close). "
            "Requires cond_value, valid_days (1-100), and positive limit price. "
            "Do NOT pass cond_track_type."
        ),
    ),
    EntrustType.COND_STOP_LOSS_MARKET.value: OrderTypeSpec(
        code=EntrustType.COND_STOP_LOSS_MARKET.value,
        canonical_alias="stop-loss-market",
        aliases=(
            "stop-loss-market",
            "stop_loss_market",
            "stop-market",
            "stop_market",
            "sl-market",
            "sl_market",
        ),
        name_zh="止损市价单",
        category="conditional",
        markets=("US",),
        supports_us_options=False,
        is_market_price=True,
        sessions_by_market=(("US", ("3",)),),
        notes=(
            "US equity exit-only stop-loss market order (sell/short-close, session 3 only). "
            "Requires cond_value and valid_days (1-100); omit price and cond_track_type."
        ),
    ),
    EntrustType.COND_TRACK_STOP_LOSS_POINT.value: OrderTypeSpec(
        code=EntrustType.COND_TRACK_STOP_LOSS_POINT.value,
        canonical_alias="trailing-stop-limit",
        aliases=(
            "trailing-stop-limit",
            "trailing_stop_limit",
            "trail-stop-limit",
            "trail_stop_limit",
            "track-stop-limit",
            "track_stop_limit",
            "tsl-limit",
            "tsl_limit",
        ),
        name_zh="追踪止损限价单",
        category="conditional",
        markets=("HK", "US"),
        supports_us_options=False,
        is_market_price=False,
        sessions_by_market=(
            ("HK", ("3", "5")),
            ("US", ("3", "7")),
        ),
        requires_cond_track=True,
        notes=(
            "Exit-only trailing stop limit order (sell/short-close). "
            "Requires cond_track_type (1=pct, 2=spread), cond_value, valid_days (1-100), and price."
        ),
    ),
    EntrustType.COND_TRACK_STOP_LOSS_MARKET.value: OrderTypeSpec(
        code=EntrustType.COND_TRACK_STOP_LOSS_MARKET.value,
        canonical_alias="trailing-stop-market",
        aliases=(
            "trailing-stop-market",
            "trailing_stop_market",
            "trail-stop-market",
            "trail_stop_market",
            "track-stop-market",
            "track_stop_market",
            "tsl-market",
            "tsl_market",
        ),
        name_zh="追踪止损市价单",
        category="conditional",
        markets=("US",),
        supports_us_options=False,
        is_market_price=True,
        sessions_by_market=(("US", ("3",)),),
        requires_cond_track=True,
        notes=(
            "US equity exit-only trailing stop market order (sell/short-close, session 3 only). "
            "Requires cond_track_type (1=pct, 2=spread), cond_value, and valid_days (1-100)."
        ),
    ),
}


def _build_order_type_aliases() -> dict[str, EntrustType]:
    aliases: dict[str, EntrustType] = {}
    for code, spec in ORDER_TYPE_SPECS.items():
        enum_member = EntrustType(code)
        aliases[code] = enum_member
        for alias in spec.aliases:
            aliases[alias] = enum_member
    return aliases


ORDER_TYPE_ALIASES: dict[str, EntrustType] = _build_order_type_aliases()


def normalize_side(side: str | EntrustBs) -> str:
    """Normalize buy/sell/short-open/short-close into Huasheng `entrustBs` code.

    Official Huasheng OpenAPI semantics:
    - ``1`` = buy (多头开仓)
    - ``2`` = sell (多头平仓)
    - ``3`` = short-close / buy-to-cover (空头平仓)
    - ``4`` = short-open / sell-short (空头开仓)
    """
    if isinstance(side, EntrustBs):
        return side.value
    cleaned = str(side).strip().lower()
    if cleaned in _SIDE_MAP:
        return _SIDE_MAP[cleaned].value
    raise ValidationError(
        f"Unsupported order side '{side}'",
        code="INVALID_SIDE",
        hint="Use buy (1), sell (2), short-close (3), or short-open (4)",
    )


def side_display_name(side_code: str) -> str:
    """Return canonical human-readable side name for an `entrustBs` code."""
    return _SIDE_DISPLAY.get(side_code, side_code)


def normalize_entrust_type(entrust_type: str | EntrustType) -> str:
    """Normalize order type name or code into Huasheng `entrustType` code."""
    if isinstance(entrust_type, EntrustType):
        return entrust_type.value
    cleaned = str(entrust_type).strip().lower()
    if cleaned in ORDER_TYPE_ALIASES:
        return ORDER_TYPE_ALIASES[cleaned].value
    raise ValidationError(
        f"Unsupported entrust_type '{entrust_type}'",
        code="INVALID_ENTRUST_TYPE",
        hint=(
            "Use limit, market, enhanced-limit, auction, auction-limit, special-limit, "
            "dark, odd-lot, iceberg-limit, hidden-limit, take-profit-limit, take-profit-market, "
            "stop-loss-limit, stop-loss-market, trailing-stop-limit, trailing-stop-market, "
            "or codes 0-11/31-36. Run `huasheng order types` to list all supported types."
        ),
    )


def entrust_type_display_name(etype: str) -> str:
    """Return canonical human-readable alias for an `entrustType` code."""
    spec = ORDER_TYPE_SPECS.get(etype)
    return spec.canonical_alias if spec is not None else etype


def session_display_name(session_code: str) -> str:
    """Return canonical human-readable session name for a `sessionType` code."""
    return _SESSION_DISPLAY.get(session_code, session_code)


def normalize_session_type(
    session_type: str | SessionType | None,
    *,
    is_conditional: bool,
) -> str:
    """Normalize numeric or semantic session name and enforce regular vs conditional domain."""
    if session_type is None or str(session_type).strip() == "":
        return (
            SessionType.COND_ORDER_DEFAULT.value
            if is_conditional
            else SessionType.GENERAL_ORDER_NO.value
        )

    cleaned = str(session_type).strip().lower()

    if cleaned in ("overnight", "us-overnight", "us_overnight"):
        raise ValidationError(
            "Overnight orders are not supported on /trade/TradeEntrust",
            code="OVERNIGHT_ORDER_UNSUPPORTED",
            hint=(
                "Huasheng OpenAPI exposes overnight market data via /hq/UsOverNightTradeCodes, "
                "but /trade/TradeEntrust sessionType only supports 0/1 (regular) and "
                "3/5/7 (conditional)."
            ),
        )

    if cleaned in ("regular", "rth", "intraday", "no"):
        eff = (
            SessionType.COND_ORDER_DEFAULT.value
            if is_conditional
            else SessionType.GENERAL_ORDER_NO.value
        )
    elif cleaned in (
        "extended",
        "pre-post",
        "pre_post",
        "before-after",
        "before_after",
        "yes",
    ):
        eff = (
            SessionType.COND_ORDER_US_DEFAULT_BEFOREAFTER.value
            if is_conditional
            else SessionType.GENERAL_ORDER_YES.value
        )
    elif cleaned in ("dark", "hk-dark", "hk_dark", "regular-dark", "regular_dark"):
        if not is_conditional:
            raise ValidationError(
                f"Session '{session_type}' (5) is only valid for HK conditional orders",
                code="INVALID_SESSION_TYPE",
                hint=(
                    "For regular HK IPO dark-pool orders, use `--type dark --session 0`. "
                    "For HK conditional orders allowing dark pool, use `--session 5` (or `dark`)."
                ),
            )
        eff = SessionType.COND_ORDER_HK_DEFAULT_HIDDEN.value
    else:
        eff = cleaned

    if is_conditional:
        if eff not in CONDITIONAL_SESSION_TYPES:
            extra_note = (
                " Note: sessionType 6/8/9 are not accepted on /trade/TradeEntrust; "
                "use 3 (regular), 5 (HK regular+dark), or 7 (US regular+pre/post)."
                if eff in ("6", "8", "9")
                else " Use 3/regular, 5/dark (HK), or 7/extended (US conditional limit)."
            )
            raise ValidationError(
                f"Conditional order requires session_type in "
                f"{sorted(CONDITIONAL_SESSION_TYPES)}, got '{session_type}'",
                code="INVALID_SESSION_TYPE",
                hint=extra_note.strip(),
            )
    else:
        if eff not in REGULAR_SESSION_TYPES:
            raise ValidationError(
                f"Regular order requires session_type in "
                f"{sorted(REGULAR_SESSION_TYPES)}, got '{session_type}'",
                code="INVALID_SESSION_TYPE",
                hint="Use session_type 0/regular or 1/extended (US equity limit orders).",
            )

    return eff


def normalize_cond_track_type(cond_track_type: str | CondTrackType) -> str:
    """Normalize `condTrackType` alias/code (`1`/`pct`, `2`/`spread`, `3`/`price`)."""
    raw = cond_track_type.value if isinstance(cond_track_type, CondTrackType) else cond_track_type
    cleaned = str(raw).strip().lower()
    if cleaned in _TRACK_MAP:
        return _TRACK_MAP[cleaned]
    raise ValidationError(
        f"Invalid cond_track_type '{cond_track_type}'",
        code="INVALID_COND_TRACK_TYPE",
        hint=(
            "Use 1/pct (percentage) or 2/spread (price spread) for trailing stop orders (35/36). "
            "Value 3 (FIX_PRICE) is query-response-only and cannot be sent on placement."
        ),
    )


def _supported_types_summary(market: str, *, is_option: bool) -> str:
    items: list[str] = []
    for code, spec in ORDER_TYPE_SPECS.items():
        if market not in spec.markets:
            continue
        if is_option and not spec.supports_us_options:
            continue
        items.append(f"{spec.canonical_alias} ({code})")
    return ", ".join(items)


def validate_market_and_session(
    resolved: ResolvedSymbol,
    etype: str,
    eff_session: str,
) -> list[str]:
    """Validate `(market, is_option, entrust_type, session_type)` and return warnings."""
    spec = ORDER_TYPE_SPECS[etype]
    warnings: list[str] = []

    if resolved.market not in spec.markets:
        supported = _supported_types_summary(resolved.market, is_option=resolved.is_option)
        market_hint = (
            " For HK market-like execution, use enhanced-limit (2), auction (1), or limit (3)."
            if resolved.market == "HK" and etype == EntrustType.MARKET.value
            else ""
        )
        raise ValidationError(
            f"Order type '{spec.canonical_alias}' ({etype}, {spec.name_zh}) is not supported "
            f"for {resolved.market} ({resolved.canonical})",
            code="UNSUPPORTED_ORDER_TYPE_FOR_MARKET",
            hint=f"Supported types for {resolved.market}: {supported}.{market_hint}",
        )

    if resolved.is_option and not spec.supports_us_options:
        supported = _supported_types_summary(resolved.market, is_option=True)
        raise ValidationError(
            f"Order type '{spec.canonical_alias}' ({etype}, {spec.name_zh}) is not supported "
            f"for US options ({resolved.canonical})",
            code="UNSUPPORTED_ORDER_TYPE_FOR_MARKET",
            hint=f"Supported types for US options: {supported}.",
        )

    allowed_sessions = spec.sessions_for_market(resolved.market)
    if resolved.is_option:
        allowed_sessions = ("0",)

    if eff_session not in allowed_sessions:
        if resolved.is_option:
            hint = f"US options only support session_type 0 (regular), got '{eff_session}'."
        elif spec.category == "conditional":
            hint = (
                f"For {resolved.market} conditional order '{spec.canonical_alias}' ({etype}), "
                f"allowed session_type values are {list(allowed_sessions)} "
                "(3=regular, 5=HK regular+dark, 7=US regular+pre/post for limit orders only)."
            )
        else:
            hint = (
                f"For {resolved.market} order '{spec.canonical_alias}' ({etype}), "
                f"allowed session_type values are {list(allowed_sessions)} "
                "(extended session 1 is only supported on US equity limit/iceberg-limit/"
                "hidden-limit orders)."
            )
        raise ValidationError(
            f"Session type '{eff_session}' ({session_display_name(eff_session)}) is not supported "
            f"for '{spec.canonical_alias}' ({etype}) on {resolved.canonical}",
            code="UNSUPPORTED_SESSION_FOR_MARKET",
            hint=hint,
        )

    if spec.legacy_warning:
        warnings.append(spec.legacy_warning)

    return warnings


def validate_conditional_side(etype: str, side_code: str, market: str) -> None:
    """Validate order side compatibility with market and conditional exit-only semantics."""
    if market in ("SH", "SZ") and side_code in (
        EntrustBs.SHORT_SELL.value,
        EntrustBs.SHORT_BUY.value,
    ):
        raise ValidationError(
            f"Short side '{side_display_name(side_code)}' ({side_code}) is not supported "
            f"for {market} Stock Connect orders",
            code="INVALID_SIDE_FOR_MARKET",
            hint="Use buy (1) or sell (2) for SH/SZ orders.",
        )

    if etype not in CONDITIONAL_ENTRUST_TYPES:
        return

    spec = ORDER_TYPE_SPECS[etype]
    if side_code == EntrustBs.BUY.value:
        raise ValidationError(
            f"Conditional order '{spec.canonical_alias}' ({etype}, {spec.name_zh}) does not "
            "support side 'buy' (1, 多头开仓). Upstream Huasheng OpenAPI rejects buy-side "
            "conditional orders with 2001:业务参数错误.",
            code="INVALID_CONDITIONAL_SIDE",
            subtype="conditional_buy_unsupported",
            hint=(
                "Huasheng OpenAPI conditional types 31-36 are strictly stop-profit/stop-loss/"
                "trailing-stop exit orders requiring --side sell (2, 多头平仓) or "
                "--side short-close (3, 空头平仓). Multi-day GTC / dip-buy conditional orders "
                "are NOT exposed by HSOpenAPIGateway v2.4.1; use a regular Day limit order "
                "(`huasheng order buy ... --type limit`) instead."
            ),
        )

    if side_code == EntrustBs.SHORT_BUY.value:
        raise ValidationError(
            f"Conditional order '{spec.canonical_alias}' ({etype}, {spec.name_zh}) does not "
            "support side 'short-open' (4, 空头开仓).",
            code="INVALID_CONDITIONAL_SIDE",
            subtype="conditional_short_open_unsupported",
            hint=(
                "Conditional types 31-36 only support exit sides: "
                "--side sell (2, 多头平仓) or --side short-close (3, 空头平仓)."
            ),
        )


def validate_conditional_trigger_vs_quote(
    *,
    symbol: str,
    etype: str,
    side_code: str,
    cond_val_dec: Decimal,
    price_dec: Decimal | None,
    cond_track_type: str | None,
    last_price: float,
    max_price_deviation_pct: float,
    allow_price_deviation: bool,
) -> list[str]:
    """Validate conditional trigger direction & limit price relative to live quote."""
    warnings: list[str] = []
    if last_price <= 0:
        warnings.append(
            f"Last price is {last_price} (<= 0) for {symbol}; "
            "skipped conditional trigger direction check"
        )
        return warnings

    last_dec = Decimal(str(last_price))
    spec = ORDER_TYPE_SPECS[etype]
    side_name = side_display_name(side_code)

    if etype in TAKE_PROFIT_ENTRUST_TYPES:
        if side_code == EntrustBs.SELL.value and cond_val_dec <= last_dec:
            raise ValidationError(
                f"Take-profit sell trigger ({cond_val_dec}) must be greater than last price "
                f"({last_price}) for {symbol}",
                code="INVALID_TRIGGER_PRICE",
                subtype="invalid_trigger_direction",
                hint=(
                    f"Raise --trigger/--cond-value above {last_price} for a long take-profit "
                    "sell order, or use stop-loss (33/34) if targeting a price below market."
                ),
                details={
                    "symbol": symbol,
                    "entrust_type": etype,
                    "side": side_name,
                    "trigger_price": float(cond_val_dec),
                    "last_price": last_price,
                },
            )
        if side_code == EntrustBs.SHORT_SELL.value and cond_val_dec >= last_dec:
            raise ValidationError(
                f"Take-profit short-close trigger ({cond_val_dec}) must be less than last price "
                f"({last_price}) for {symbol}",
                code="INVALID_TRIGGER_PRICE",
                subtype="invalid_trigger_direction",
                hint=(
                    f"Lower --trigger/--cond-value below {last_price} for a short take-profit "
                    "cover order, or use stop-loss (33/34) if targeting a price above market."
                ),
                details={
                    "symbol": symbol,
                    "entrust_type": etype,
                    "side": side_name,
                    "trigger_price": float(cond_val_dec),
                    "last_price": last_price,
                },
            )
    elif etype in STOP_LOSS_ENTRUST_TYPES:
        if side_code == EntrustBs.SELL.value and cond_val_dec >= last_dec:
            raise ValidationError(
                f"Stop-loss sell trigger ({cond_val_dec}) must be less than last price "
                f"({last_price}) for {symbol}",
                code="INVALID_TRIGGER_PRICE",
                subtype="invalid_trigger_direction",
                hint=(
                    f"Lower --trigger/--cond-value below {last_price} for a long stop-loss "
                    "sell order, or use take-profit (31/32) if targeting a price above market."
                ),
                details={
                    "symbol": symbol,
                    "entrust_type": etype,
                    "side": side_name,
                    "trigger_price": float(cond_val_dec),
                    "last_price": last_price,
                },
            )
        if side_code == EntrustBs.SHORT_SELL.value and cond_val_dec <= last_dec:
            raise ValidationError(
                f"Stop-loss short-close trigger ({cond_val_dec}) must be greater than last price "
                f"({last_price}) for {symbol}",
                code="INVALID_TRIGGER_PRICE",
                subtype="invalid_trigger_direction",
                hint=(
                    f"Raise --trigger/--cond-value above {last_price} for a short stop-loss "
                    "cover order, or use take-profit (31/32) if targeting a price below market."
                ),
                details={
                    "symbol": symbol,
                    "entrust_type": etype,
                    "side": side_name,
                    "trigger_price": float(cond_val_dec),
                    "last_price": last_price,
                },
            )
    elif (
        etype in TRAILING_ENTRUST_TYPES
        and cond_track_type == CondTrackType.PRICE.value
        and cond_val_dec >= last_dec
    ):
        raise ValidationError(
            f"Trailing stop price spread ({cond_val_dec}) must be less than last price "
            f"({last_price}) for {symbol}",
            code="INVALID_COND_VALUE",
            hint=f"Pass a positive spread smaller than {last_price}.",
            details={
                "symbol": symbol,
                "entrust_type": etype,
                "cond_track_type": cond_track_type,
                "cond_value": float(cond_val_dec),
                "last_price": last_price,
            },
        )

    # Limit price vs trigger price checks on fixed-trigger conditional limit orders (31 / 33)
    if price_dec is not None and etype in (
        EntrustType.COND_STOP_PROFIT_POINT.value,
        EntrustType.COND_STOP_LOSS_POINT.value,
    ):
        if not allow_price_deviation:
            dev_pct = abs(float(price_dec - cond_val_dec)) / float(cond_val_dec) * 100.0
            if dev_pct > max_price_deviation_pct:
                raise ValidationError(
                    f"Conditional order limit price {price_dec} deviates {dev_pct:.2f}% from "
                    f"trigger price {cond_val_dec} (limit {max_price_deviation_pct:.2f}%)",
                    code="PRICE_DEVIATION",
                    subtype="price_deviation_exceeded",
                    hint=(
                        "Verify limit vs trigger price or pass allow_price_deviation=True "
                        "/ --allow-deviation"
                    ),
                    details={
                        "symbol": symbol,
                        "order_price": float(price_dec),
                        "trigger_price": float(cond_val_dec),
                        "deviation_pct": round(dev_pct, 4),
                        "max_price_deviation_pct": max_price_deviation_pct,
                    },
                )

        if side_code == EntrustBs.SELL.value and price_dec > cond_val_dec:
            warnings.append(
                f"{spec.canonical_alias} sell limit price ({price_dec}) is above trigger price "
                f"({cond_val_dec}); the triggered order may not fill immediately if price drops."
            )
        elif side_code == EntrustBs.SHORT_SELL.value and price_dec < cond_val_dec:
            warnings.append(
                f"{spec.canonical_alias} short-close limit price ({price_dec}) is below trigger "
                f"price ({cond_val_dec}); the triggered cover order may not fill immediately "
                "if price rises."
            )

    return warnings


def list_order_types(
    *,
    market: str | None = None,
    kind: str = "all",
) -> list[dict[str, Any]]:
    """Return structured order-type metadata filtered by market and category."""
    kind_clean = kind.strip().lower()
    if kind_clean not in ("all", "regular", "conditional"):
        raise ValidationError(
            f"Unsupported order kind '{kind}'",
            code="INVALID_KIND",
            hint="Use all, regular, or conditional.",
        )

    mkt_filter: str | None = None
    if market is not None and market.strip().lower() != "all":
        mkt_filter = normalize_market(market)
        if mkt_filter not in ("HK", "US", "SH", "SZ"):
            raise ValidationError(
                f"Unsupported securities market '{market}' for order types",
                code="INVALID_MARKET",
                hint="Use all, HK, US, SH, or SZ.",
            )

    results: list[dict[str, Any]] = []
    for spec in ORDER_TYPE_SPECS.values():
        if kind_clean != "all" and spec.category != kind_clean:
            continue
        if mkt_filter is not None and mkt_filter not in spec.markets:
            continue
        results.append(spec.to_dict())
    return results


__all__ = [
    "CONDITIONAL_ENTRUST_TYPES",
    "CONDITIONAL_MARKET_ENTRUST_TYPES",
    "CONDITIONAL_SESSION_TYPES",
    "ICEBERG_ENTRUST_TYPES",
    "MARKET_ENTRUST_TYPES",
    "MAX_COND_VALID_DAYS",
    "ORDER_TYPE_ALIASES",
    "ORDER_TYPE_SPECS",
    "OrderTypeSpec",
    "REGULAR_SESSION_TYPES",
    "STOP_LOSS_ENTRUST_TYPES",
    "TAKE_PROFIT_ENTRUST_TYPES",
    "TRAILING_ENTRUST_TYPES",
    "VALID_COND_TRACK_REQUEST_TYPES",
    "entrust_type_display_name",
    "list_order_types",
    "normalize_cond_track_type",
    "normalize_entrust_type",
    "normalize_session_type",
    "normalize_side",
    "session_display_name",
    "side_display_name",
    "validate_conditional_side",
    "validate_conditional_trigger_vs_quote",
    "validate_market_and_session",
]
