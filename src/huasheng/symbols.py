"""Symbol parsing, normalization, and option code utilities for Huasheng OpenAPI."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from huasheng.constants import (
    FUTURES_ROOT_DATA_TYPE,
    DataType,
    ExchangeType,
    MktTmType,
    OptionType,
)
from huasheng.errors import SymbolError, ValidationError

_RECOGNIZED_SUFFIXES = frozenset({"HK", "US", "SH", "SZ"})
_ALLOWED_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_US_OPTION_RE = re.compile(r"^([A-Z]+)(\d{6})([CP])(\d{5,})$")
_HK_FUTURE_RE = re.compile(r"^([A-Z]+)(MAIN|\d{4})$", re.IGNORECASE)

# Sort longest futures root first so e.g. MNQ matches before NQ, MYM before YM.
_FUTURES_ROOTS_ALT = "|".join(
    re.escape(root) for root in sorted(FUTURES_ROOT_DATA_TYPE.keys(), key=len, reverse=True)
)
_GLOBAL_FUTURE_RE = re.compile(
    rf"^({_FUTURES_ROOTS_ALT})(MAIN|\d{{2,4}}|[FGHJKMNQUVXZ]\d{{1,2}})$",
    re.IGNORECASE,
)

_MARKET_ALIASES: dict[str, str] = {
    "HK": "HK",
    "K": "HK",
    "US": "US",
    "P": "US",
    "SH": "SH",
    "T": "SH",
    "SZ": "SZ",
    "V": "SZ",
    "FUTURES": "FUTURES",
    "FUTURE": "FUTURES",
}

_MARKET_TO_EXCHANGE: dict[str, str] = {
    "HK": ExchangeType.K.value,
    "US": ExchangeType.P.value,
    "SH": ExchangeType.T.value,
    "SZ": ExchangeType.V.value,
}


@dataclass(frozen=True, slots=True)
class ResolvedSymbol:
    """Normalized representation of a Huasheng tradable/quotable symbol."""

    canonical: str
    code: str
    wire_code: str
    market: str
    exchange_type: str | None
    data_type: int
    is_option: bool = False
    is_future: bool = False
    default_mkt_tm_type: int = MktTmType.HK_ASHARE

    def to_security_param(self) -> dict[str, Any]:
        """Return Huasheng `/hq/*` Security JSON object."""
        return {"dataType": int(self.data_type), "code": self.wire_code}


def normalize_market(market: str) -> str:
    """Normalize market or exchangeType code into HK/US/SH/SZ/FUTURES."""
    cleaned = market.strip().upper()
    if cleaned in _MARKET_ALIASES:
        return _MARKET_ALIASES[cleaned]
    raise SymbolError(
        f"Unsupported market '{market}'",
        symbol=market,
        suggestions=["HK", "US", "SH", "SZ", "FUTURES"],
        hint="Use one of HK, US, SH, SZ, FUTURES (or K, P, t, v)",
    )


def market_to_exchange_type(market: str) -> str:
    """Convert market code (HK/US/SH/SZ or K/P/t/v) into Huasheng exchangeType."""
    norm = normalize_market(market)
    if norm not in _MARKET_TO_EXCHANGE:
        raise SymbolError(
            f"Market '{market}' does not map to a securities exchangeType",
            symbol=market,
            suggestions=["HK", "US", "SH", "SZ"],
        )
    return _MARKET_TO_EXCHANGE[norm]


def _default_data_type_for_market(market: str, security_type: str | None) -> int:
    stype = (security_type or "").strip().lower()
    if market == "HK":
        mapping = {
            "": DataType.HK_STOCK,
            "stock": DataType.HK_STOCK,
            "index": DataType.HK_INDEX,
            "etf": DataType.HK_ETF,
            "warrant": DataType.HK_WARRANT,
            "cbbc": DataType.HK_CBBC,
            "bond": DataType.HK_BOND,
            "future": DataType.HK_INDEX_FUTURES,
            "futures": DataType.HK_INDEX_FUTURES,
            "inline": DataType.HK_INLINE,
        }
        if stype in mapping:
            return int(mapping[stype])
    elif market == "US":
        mapping = {
            "": DataType.US_STOCK,
            "stock": DataType.US_STOCK,
            "index": DataType.US_INDEX,
            "etf": DataType.US_ETF,
            "option": DataType.US_OPTION,
            "otc": DataType.US_OTC,
        }
        if stype in mapping:
            return int(mapping[stype])
    elif market in ("SH", "SZ"):
        mapping = {
            "": DataType.ASHARE_STOCK,
            "stock": DataType.ASHARE_STOCK,
            "index": DataType.ASHARE_INDEX,
            "etf": DataType.ASHARE_ETF,
            "ksh": DataType.ASHARE_KSH,
        }
        if stype in mapping:
            return int(mapping[stype])
    elif market == "FUTURES":
        return int(DataType.HK_FUTURES)
    raise ValidationError(
        f"Unsupported security_type '{security_type}' for market '{market}'",
        code="INVALID_SECURITY_TYPE",
    )


def _suggest_for_bare_symbol(body: str) -> list[str]:
    upper = body.upper()
    if body.isdigit():
        if len(body) == 6:
            if body.startswith("6"):
                return [f"{body}.SH"]
            if body.startswith(("0", "3")):
                return [f"{body}.SZ"]
            return [f"{body}.SH", f"{body}.SZ"]
        if 1 <= len(body) <= 5:
            return [f"{body.zfill(5)}.HK"]
        return [f"{body}.HK", f"{body}.SH", f"{body}.SZ"]
    return [f"{upper}.US"]


def parse_symbol(
    symbol: str,
    *,
    market: str | None = None,
    security_type: str | None = None,
    data_type: int | None = None,
    allow_bare_us: bool = False,
) -> ResolvedSymbol:
    """Parse user/AI symbol input into canonical and Huasheng wire representation."""
    if not isinstance(symbol, str):
        raise SymbolError("Symbol must be a string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in symbol):
        raise SymbolError(
            "Symbol contains invalid control characters",
            symbol=symbol,
        )

    raw = symbol.strip()
    if not raw:
        raise SymbolError("Symbol cannot be empty", symbol=symbol)
    if (
        not _ALLOWED_SYMBOL_RE.match(raw)
        or ".." in raw
        or raw.startswith((".", "-"))
        or raw.endswith((".", "-"))
    ):
        raise SymbolError(
            f"Invalid symbol '{symbol}': contains disallowed characters or path tokens",
            symbol=symbol,
            hint=(
                "Symbols may only contain letters, digits, '.', '_', or '-' "
                "(e.g. 00700.HK, AAPL.US)"
            ),
        )

    explicit_market = normalize_market(market) if market else None
    stype = security_type.strip().lower() if security_type else None

    suffix_market: str | None = None
    body = raw
    if "." in raw:
        head, tail = raw.rsplit(".", 1)
        tail_upper = tail.upper()
        if tail_upper in _RECOGNIZED_SUFFIXES:
            if not head or head.startswith((".", "-")) or head.endswith((".", "-")):
                raise SymbolError(f"Invalid symbol '{symbol}'", symbol=symbol)
            suffix_market = tail_upper
            body = head

    if explicit_market and suffix_market and explicit_market != suffix_market:
        raise SymbolError(
            f"Symbol '{symbol}' suffix '.{suffix_market}' conflicts with "
            f"market '{explicit_market}'",
            symbol=symbol,
            suggestions=[f"{body}.{explicit_market}", f"{body}.{suffix_market}"],
        )

    eff_market = explicit_market or suffix_market

    # 1. US Options (bare or .US)
    body_upper = body.upper()
    if eff_market in (None, "US") and _US_OPTION_RE.match(body_upper) and stype in (None, "option"):
        dt = int(data_type) if data_type is not None else int(DataType.US_OPTION)
        return ResolvedSymbol(
            canonical=f"{body_upper}.US",
            code=body_upper,
            wire_code=body_upper,
            market="US",
            exchange_type=ExchangeType.P.value,
            data_type=dt,
            is_option=True,
            is_future=False,
            default_mkt_tm_type=int(MktTmType.MID_SESSION),
        )

    # 2. Hong Kong Equities / ETFs / Derivatives / HK Futures
    if eff_market == "HK":
        hk_fut_match = _HK_FUTURE_RE.match(body)
        is_hk_future = (
            stype in ("future", "futures")
            or (data_type is not None and 10009 <= int(data_type) <= 10015)
            or (not body.isdigit() and hk_fut_match is not None)
        )
        if is_hk_future:
            if hk_fut_match:
                root, contract_tail = hk_fut_match.group(1).upper(), hk_fut_match.group(2)
                normalized_tail = (
                    "main" if contract_tail.lower() == "main" else contract_tail.upper()
                )
                code = f"{root}{normalized_tail}"
            else:
                code = body_upper
            wire_code = f"{code}.HK"
            dt = int(data_type) if data_type is not None else int(DataType.HK_INDEX_FUTURES)
            return ResolvedSymbol(
                canonical=wire_code,
                code=code,
                wire_code=wire_code,
                market="HK",
                exchange_type=ExchangeType.K.value,
                data_type=dt,
                is_option=False,
                is_future=True,
                default_mkt_tm_type=int(MktTmType.HK_ASHARE),
            )

        code = body.zfill(5) if body.isdigit() and len(body) <= 5 else body_upper
        wire_code = f"{code}.HK"
        dt = (
            int(data_type)
            if data_type is not None
            else _default_data_type_for_market("HK", stype)
        )
        return ResolvedSymbol(
            canonical=wire_code,
            code=code,
            wire_code=wire_code,
            market="HK",
            exchange_type=ExchangeType.K.value,
            data_type=dt,
            is_option=False,
            is_future=False,
            default_mkt_tm_type=int(MktTmType.HK_ASHARE),
        )

    # 3. US Equities / ETFs / Indices / OTC
    if eff_market == "US":
        code = body_upper
        dt = (
            int(data_type)
            if data_type is not None
            else _default_data_type_for_market("US", stype)
        )
        return ResolvedSymbol(
            canonical=f"{code}.US",
            code=code,
            wire_code=code,
            market="US",
            exchange_type=ExchangeType.P.value,
            data_type=dt,
            is_option=(dt == int(DataType.US_OPTION)),
            is_future=False,
            default_mkt_tm_type=int(MktTmType.MID_SESSION),
        )

    # 4. China A-Shares (SH / SZ)
    if eff_market in ("SH", "SZ"):
        code = body_upper
        wire_code = f"{code}.{eff_market}"
        ex = ExchangeType.T.value if eff_market == "SH" else ExchangeType.V.value
        dt = (
            int(data_type)
            if data_type is not None
            else _default_data_type_for_market(eff_market, stype)
        )
        return ResolvedSymbol(
            canonical=wire_code,
            code=code,
            wire_code=wire_code,
            market=eff_market,
            exchange_type=ex,
            data_type=dt,
            is_option=False,
            is_future=False,
            default_mkt_tm_type=int(MktTmType.HK_ASHARE),
        )

    # 5. US / Global Futures (no .US suffix on wire)
    fut_match = _GLOBAL_FUTURE_RE.match(body)
    if eff_market == "FUTURES" or stype in ("future", "futures") or fut_match is not None:
        if fut_match is not None:
            root = fut_match.group(1).upper()
            tail = fut_match.group(2)
            norm_tail = "main" if tail.lower() == "main" else tail.upper()
            code = f"{root}{norm_tail}"
            default_dt = FUTURES_ROOT_DATA_TYPE[root]
        else:
            code = body_upper
            default_dt = int(DataType.HK_FUTURES)
        dt = int(data_type) if data_type is not None else default_dt
        return ResolvedSymbol(
            canonical=code,
            code=code,
            wire_code=code,
            market="FUTURES",
            exchange_type=None,
            data_type=dt,
            is_option=False,
            is_future=True,
            default_mkt_tm_type=int(MktTmType.MID_SESSION),
        )

    # 6. Bare US equity allowed only when explicitly opted-in (e.g. read-only helpers)
    if allow_bare_us and re.match(r"^[A-Za-z][A-Za-z0-9.]{0,11}$", body):
        code = body_upper
        dt = int(data_type) if data_type is not None else int(DataType.US_STOCK)
        return ResolvedSymbol(
            canonical=f"{code}.US",
            code=code,
            wire_code=code,
            market="US",
            exchange_type=ExchangeType.P.value,
            data_type=dt,
            is_option=False,
            is_future=False,
            default_mkt_tm_type=int(MktTmType.MID_SESSION),
        )

    suggestions = _suggest_for_bare_symbol(body)
    raise SymbolError(
        f"Ambiguous symbol '{symbol}': market suffix (.HK, .US, .SH, .SZ) is required",
        symbol=symbol,
        suggestions=suggestions,
        hint=f"Specify a market suffix, for example: {', '.join(suggestions)}",
    )


def normalize_symbol(
    symbol: str,
    *,
    market: str | None = None,
    security_type: str | None = None,
    data_type: int | None = None,
    allow_bare_us: bool = False,
) -> str:
    """Return canonical `<CODE>.<MARKET>` (or futures code) string."""
    return parse_symbol(
        symbol,
        market=market,
        security_type=security_type,
        data_type=data_type,
        allow_bare_us=allow_bare_us,
    ).canonical


def format_us_option_code(
    underlying: str,
    expire_date: str,
    option_type: str,
    strike_price: str | float | int | Decimal,
) -> str:
    """Build an official Huasheng US option code (e.g. AAPL220916C3000000).

    Follows official `option-code-rules.html`:
    [UNDERLYING] + [yyMMdd] + [C|P] + [strike * 10000 zero-padded to >=5 chars].
    """
    base = underlying.strip().upper()
    if base.endswith(".US"):
        base = base[:-3]
    if not base or not re.match(r"^[A-Z]+$", base):
        raise SymbolError(f"Invalid option underlying '{underlying}'", symbol=underlying)

    digits = re.sub(r"[-/]", "", expire_date.strip())
    if len(digits) == 8 and digits.isdigit():
        yymmdd = digits[2:]
    elif len(digits) == 6 and digits.isdigit():
        yymmdd = digits
    else:
        raise ValidationError(
            f"Invalid option expire_date '{expire_date}'; expected YYYYMMDD, YYYY/MM/DD, or YYMMDD",
            code="INVALID_EXPIRE_DATE",
        )

    otype = option_type.strip().upper()
    if otype in ("CALL", "C"):
        opt_char = OptionType.CALL.value
    elif otype in ("PUT", "P"):
        opt_char = OptionType.PUT.value
    else:
        raise ValidationError(
            f"Invalid option_type '{option_type}'; expected C/CALL or P/PUT",
            code="INVALID_OPTION_TYPE",
        )

    try:
        dec = Decimal(str(strike_price).strip())
    except InvalidOperation as exc:
        raise ValidationError(
            f"Invalid strike_price '{strike_price}'",
            code="INVALID_STRIKE_PRICE",
        ) from exc
    if dec <= 0:
        raise ValidationError(
            f"Option strike_price must be positive, got {strike_price}",
            code="INVALID_STRIKE_PRICE",
        )

    scaled = int((dec * Decimal("10000")).to_integral_value())
    strike_str = str(scaled).zfill(5)
    return f"{base}{yymmdd}{opt_char}{strike_str}"


def parse_us_option_code(code: str) -> dict[str, Any]:
    """Parse a US option code (with or without .US) into its components."""
    cleaned = code.strip().upper()
    if cleaned.endswith(".US"):
        cleaned = cleaned[:-3]
    match = _US_OPTION_RE.match(cleaned)
    if not match:
        raise SymbolError(
            f"Invalid US option code '{code}'",
            symbol=code,
            hint="Expected format like AAPL220916C3000000",
        )
    underlying, yymmdd, opt_type, strike_raw = match.groups()
    strike_price = Decimal(strike_raw) / Decimal("10000")
    return {
        "code": cleaned,
        "canonical": f"{cleaned}.US",
        "underlying": underlying,
        "expire_yymmdd": yymmdd,
        "expire_date": f"20{yymmdd}",
        "option_type": opt_type,
        "strike_raw": strike_raw,
        "strike_price": strike_price,
    }


__all__ = [
    "ResolvedSymbol",
    "format_us_option_code",
    "market_to_exchange_type",
    "normalize_market",
    "normalize_symbol",
    "parse_symbol",
    "parse_us_option_code",
]
