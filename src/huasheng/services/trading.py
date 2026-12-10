"""High-level trading service: pre-trade guardrails, cross-process confirm_token, and helpers."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from huasheng.api.orders import OrdersAPI
from huasheng.config import HuashengConfig, resolve_state_dir
from huasheng.constants import (
    CondTrackType,
    EntrustBs,
    EntrustType,
    SessionType,
    StockStatus,
)
from huasheng.errors import ValidationError
from huasheng.models.common import EntrustResult, HuashengModel
from huasheng.models.orders import BatchCancelResult, CondOrder, DeliverItem, EntrustOrder
from huasheng.services.market import MarketService, QuoteItem
from huasheng.services.portfolio import PortfolioService, normalize_markets
from huasheng.symbols import market_to_exchange_type, parse_symbol

DEFAULT_CONFIRM_TTL_SECONDS = 300
_CONFIRM_KEY_FILENAME = "confirm_hmac.key"

_SIDE_MAP: dict[str, EntrustBs] = {
    "1": EntrustBs.BUY,
    "buy": EntrustBs.BUY,
    "2": EntrustBs.SELL,
    "sell": EntrustBs.SELL,
    "3": EntrustBs.SHORT_SELL,
    "short-open": EntrustBs.SHORT_SELL,
    "short_open": EntrustBs.SHORT_SELL,
    "short-sell": EntrustBs.SHORT_SELL,
    "short_sell": EntrustBs.SHORT_SELL,
    "4": EntrustBs.SHORT_BUY,
    "short-close": EntrustBs.SHORT_BUY,
    "short_close": EntrustBs.SHORT_BUY,
    "short-buy": EntrustBs.SHORT_BUY,
    "short_buy": EntrustBs.SHORT_BUY,
}

ORDER_TYPE_ALIASES: dict[str, EntrustType] = {
    "auction-limit": EntrustType.AUCTION_LIMIT,
    "auction_limit": EntrustType.AUCTION_LIMIT,
    "0": EntrustType.AUCTION_LIMIT,
    "auction": EntrustType.AUCTION,
    "1": EntrustType.AUCTION,
    "enhanced": EntrustType.ENHANCED_LIMIT,
    "enhanced-limit": EntrustType.ENHANCED_LIMIT,
    "enhanced_limit": EntrustType.ENHANCED_LIMIT,
    "2": EntrustType.ENHANCED_LIMIT,
    "limit": EntrustType.LIMIT,
    "3": EntrustType.LIMIT,
    "special": EntrustType.SPECIAL_LIMIT,
    "special-limit": EntrustType.SPECIAL_LIMIT,
    "special_limit": EntrustType.SPECIAL_LIMIT,
    "4": EntrustType.SPECIAL_LIMIT,
    "market": EntrustType.MARKET,
    "5": EntrustType.MARKET,
    "dark": EntrustType.DARK,
    "6": EntrustType.DARK,
    "odd": EntrustType.ODD_LOT,
    "odd-lot": EntrustType.ODD_LOT,
    "odd_lot": EntrustType.ODD_LOT,
    "7": EntrustType.ODD_LOT,
    "iceberg": EntrustType.ICEBERG_LIMIT,
    "iceberg-limit": EntrustType.ICEBERG_LIMIT,
    "iceberg_limit": EntrustType.ICEBERG_LIMIT,
    "9": EntrustType.ICEBERG_LIMIT,
    "hidden": EntrustType.HIDE_LIMIT,
    "hide-limit": EntrustType.HIDE_LIMIT,
    "hide_limit": EntrustType.HIDE_LIMIT,
    "11": EntrustType.HIDE_LIMIT,
    "31": EntrustType.COND_STOP_PROFIT_POINT,
    "32": EntrustType.COND_STOP_PROFIT_MARKET,
    "33": EntrustType.COND_STOP_LOSS_POINT,
    "34": EntrustType.COND_STOP_LOSS_MARKET,
    "35": EntrustType.COND_TRACK_STOP_LOSS_POINT,
    "36": EntrustType.COND_TRACK_STOP_LOSS_MARKET,
}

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

MARKET_ENTRUST_TYPES: frozenset[str] = frozenset(
    {
        EntrustType.MARKET.value,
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


def normalize_side(side: str | EntrustBs) -> str:
    """Normalize buy/sell/short-open/short-close into Huasheng `entrustBs` code."""
    if isinstance(side, EntrustBs):
        return side.value
    cleaned = str(side).strip().lower()
    if cleaned in _SIDE_MAP:
        return _SIDE_MAP[cleaned].value
    raise ValidationError(
        f"Unsupported order side '{side}'",
        code="INVALID_SIDE",
        hint="Use buy, sell, short-open, or short-close (or 1/2/3/4)",
    )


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
            "Use limit, market, enhanced, auction, auction-limit, special, "
            "dark, odd, iceberg, hidden, or codes 0-11/31-36"
        ),
    )


def normalize_price_str(price: str | float | Decimal | None) -> str:
    """Normalize a numeric price string while preserving non-numeric/non-finite inputs safely."""
    if price is None:
        return ""
    raw = str(price).strip()
    if raw == "":
        return ""
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        return raw
    if not dec.is_finite():
        return raw
    # Canonical numeric string without trailing insignificant zeros (keeping "0")
    if dec == 0:
        return "0"
    norm = format(dec.normalize(), "f")
    return norm.rstrip("0").rstrip(".") if "." in norm else norm


_normalize_price_str = normalize_price_str


def validate_decimal_value(
    value: str | float | Decimal,
    *,
    field_name: str = "value",
    code: str = "INVALID_PRICE",
    allow_zero: bool = False,
) -> Decimal:
    """Parse and validate a finite Decimal (> 0, or >= 0 when allow_zero=True)."""
    if isinstance(value, bool):
        raise ValidationError(f"Invalid {field_name} '{value}'", code=code)
    raw = str(value).strip()
    if not raw:
        raise ValidationError(f"{field_name} cannot be empty", code=code)
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError(f"Invalid {field_name} '{value}'", code=code) from exc
    if not dec.is_finite():
        raise ValidationError(
            f"{field_name} must be a finite number, got '{value}'",
            code=code,
        )
    if allow_zero:
        if dec < 0:
            raise ValidationError(
                f"{field_name} cannot be negative, got '{value}'",
                code=code,
            )
    elif dec <= 0:
        raise ValidationError(
            f"{field_name} must be greater than 0, got '{value}'",
            code=code,
        )
    return dec


def validate_positive_int(
    value: Any,
    *,
    field_name: str = "quantity",
    code: str = "INVALID_QUANTITY",
) -> int:
    """Parse and validate a strictly positive integer (rejecting bools and floats)."""
    if isinstance(value, (bool, float)):
        raise ValidationError(
            f"{field_name} must be a positive integer, got '{value}'",
            code=code,
        )
    try:
        parsed = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(
            f"{field_name} must be a positive integer, got '{value}'",
            code=code,
        ) from exc
    if parsed <= 0:
        raise ValidationError(
            f"{field_name} must be greater than 0, got {value}",
            code=code,
        )
    return parsed


def _normalize_confirm_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): _normalize_confirm_value(v)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
            if v is not None
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_confirm_value(item) for item in value]
    if isinstance(value, Decimal):
        return _normalize_price_str(value)
    return value


def canonical_confirm_json(action: str, params: dict[str, Any], expires_at: int) -> bytes:
    """Serialize canonical JSON payload for HMAC confirmation tokens."""
    payload = {
        "action": action,
        "params": _normalize_confirm_value(params),
        "expires_at": int(expires_at),
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _to_float_opt(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


class OrderValidationResult(HuashengModel):
    """Structured pre-trade validation output."""

    valid: bool = True
    symbol: str
    wire_code: str
    market: str
    exchange_type: str
    side: str
    entrust_type: str
    quantity: int
    price: str
    session_type: str
    estimated_value: float | None = None
    last_price: float | None = None
    lot_size: int | None = None
    max_available: float | None = None
    warnings: list[str] = []
    wire_params: dict[str, Any]


class MutationPreview(HuashengModel):
    """Dry-run preview response carrying a cross-process HMAC `confirm_token`."""

    dry_run: bool = True
    action: str
    risk: str = "high-risk-write"
    confirm_token: str
    expires_at: int
    ttl_seconds: int
    summary: dict[str, Any]
    warnings: list[str] = []


class ReconcileResult(HuashengModel):
    """Order & execution reconciliation snapshot for ambiguous order recovery."""

    market: str
    exchange_type: str
    order_id: str | None = None
    orders: list[EntrustOrder]
    executions: list[DeliverItem]
    conditional_orders: list[CondOrder] = []


class TradingService:
    """High-level stock/option trading service with pre-trade guardrails and confirmation tokens."""

    def __init__(
        self,
        orders_api: OrdersAPI,
        market_service: MarketService,
        portfolio_service: PortfolioService,
        config: HuashengConfig | None = None,
    ) -> None:
        self._orders = orders_api
        self._market_service = market_service
        self._portfolio_service = portfolio_service
        self._config = config or orders_api._transport.config

    def _state_dir(self) -> Path:
        path = resolve_state_dir(self._config.state_dir)
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)
        return path

    def _get_or_create_hmac_key(self) -> bytes:
        state_dir = self._state_dir()
        key_path = state_dir / _CONFIRM_KEY_FILENAME
        if key_path.exists():
            os.chmod(key_path, 0o600)
            return key_path.read_bytes()

        secret = secrets.token_bytes(32)
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            os.chmod(key_path, 0o600)
            return key_path.read_bytes()

        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(secret)
        finally:
            os.chmod(key_path, 0o600)
        return secret

    def _read_hmac_key_if_exists(self) -> bytes | None:
        state_dir = resolve_state_dir(self._config.state_dir)
        key_path = state_dir / _CONFIRM_KEY_FILENAME
        if not key_path.exists():
            return None
        return key_path.read_bytes()

    def issue_confirm_token(
        self,
        action: str,
        params: dict[str, Any],
        *,
        ttl_seconds: int = DEFAULT_CONFIRM_TTL_SECONDS,
        now: int | None = None,
    ) -> tuple[str, int]:
        """Generate a cross-process HMAC-SHA256 `confirm_token` (`v1.<exp>.<sig>`)."""
        key = self._get_or_create_hmac_key()
        now_ts = int(time.time()) if now is None else int(now)
        expires_at = now_ts + int(ttl_seconds)
        canonical = canonical_confirm_json(action, params, expires_at)
        sig_hex = hmac.new(key, canonical, hashlib.sha256).hexdigest()
        return f"v1.{expires_at}.{sig_hex}", expires_at

    def verify_confirm_token(
        self,
        token: str,
        action: str,
        params: dict[str, Any],
        *,
        now: int | None = None,
    ) -> None:
        """Verify a cross-process `confirm_token` with zero Gateway HTTP calls."""
        parts = token.strip().split(".")
        if len(parts) != 3 or parts[0] != "v1":
            raise ValidationError(
                "Invalid confirmation token format",
                subtype="invalid_confirm_token",
                code="INVALID_CONFIRM_TOKEN",
                hint="Re-run with --dry-run to generate a valid confirm_token",
            )
        try:
            expires_at = int(parts[1])
        except ValueError as exc:
            raise ValidationError(
                "Invalid confirmation token expiration",
                subtype="invalid_confirm_token",
                code="INVALID_CONFIRM_TOKEN",
                hint="Re-run with --dry-run to generate a valid confirm_token",
            ) from exc

        sig_hex = parts[2].lower()
        if len(sig_hex) != 64 or any(c not in "0123456789abcdef" for c in sig_hex):
            raise ValidationError(
                "Invalid confirmation token signature",
                subtype="invalid_confirm_token",
                code="INVALID_CONFIRM_TOKEN",
                hint="Re-run with --dry-run to generate a valid confirm_token",
            )

        now_ts = int(time.time()) if now is None else int(now)
        if now_ts > expires_at:
            raise ValidationError(
                "Confirmation token has expired",
                subtype="expired_confirm_token",
                code="EXPIRED_CONFIRM_TOKEN",
                hint="Re-run with --dry-run to generate a new confirm_token",
            )

        key = self._read_hmac_key_if_exists()
        if key is None:
            raise ValidationError(
                "Confirmation token key is not initialized or token does not match",
                subtype="invalid_confirm_token",
                code="INVALID_CONFIRM_TOKEN",
                hint="Re-run with --dry-run to generate a valid confirm_token",
            )

        expected = hmac.new(
            key,
            canonical_confirm_json(action, params, expires_at),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, sig_hex):
            raise ValidationError(
                "Confirmation token does not match the requested action or parameters",
                subtype="invalid_confirm_token",
                code="INVALID_CONFIRM_TOKEN",
                hint="Parameters changed after preview; re-run with --dry-run",
            )

    def normalize_order_request(
        self,
        *,
        symbol: str,
        side: str | EntrustBs,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType = EntrustType.LIMIT,
        session_type: str | SessionType | None = None,
        iceberg_display_size: int | str | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
    ) -> dict[str, Any]:
        """Locally normalize and validate static order fields (zero Gateway calls)."""
        resolved = parse_symbol(symbol)
        if resolved.exchange_type is None:
            raise ValidationError(
                f"Symbol '{symbol}' is a global futures contract; use futures trading APIs",
                code="USE_FUTURES_API",
            )

        side_code = normalize_side(side)
        etype = normalize_entrust_type(entrust_type)
        qty_int = validate_positive_int(
            quantity,
            field_name="Order quantity",
            code="INVALID_QUANTITY",
        )

        is_conditional = etype in CONDITIONAL_ENTRUST_TYPES
        is_market = etype in MARKET_ENTRUST_TYPES

        if session_type is None or str(session_type).strip() == "":
            eff_session = (
                SessionType.COND_ORDER_DEFAULT.value
                if is_conditional
                else SessionType.GENERAL_ORDER_NO.value
            )
        else:
            eff_session = str(session_type).strip()

        if is_conditional:
            if eff_session not in CONDITIONAL_SESSION_TYPES:
                raise ValidationError(
                    f"Conditional order type '{etype}' requires session_type in "
                    f"{sorted(CONDITIONAL_SESSION_TYPES)}, got '{eff_session}'",
                    code="INVALID_SESSION_TYPE",
                    hint="Use session_type 3, 5, or 7 for conditional orders",
                )
        else:
            if eff_session not in REGULAR_SESSION_TYPES:
                raise ValidationError(
                    f"Regular order type '{etype}' requires session_type in "
                    f"{sorted(REGULAR_SESSION_TYPES)}, got '{eff_session}'",
                    code="INVALID_SESSION_TYPE",
                    hint="Use session_type 0 (regular) or 1 (extended hours)",
                )

        price_dec: Decimal | None = None
        if is_market:
            raw_p = "" if price is None else str(price).strip()
            if raw_p in ("", "0", "0.0"):
                wire_price = "0" if raw_p in ("0", "0.0") else ""
            else:
                price_dec = validate_decimal_value(
                    raw_p,
                    field_name="Market order price",
                    code="INVALID_PRICE",
                    allow_zero=True,
                )
                wire_price = "0" if price_dec == 0 else raw_p
        else:
            if price is None or str(price).strip() == "":
                raise ValidationError(
                    f"Limit/point order type '{etype}' requires a positive price",
                    code="MISSING_PRICE",
                )
            raw_p = str(price).strip()
            price_dec = validate_decimal_value(
                raw_p,
                field_name="Order price",
                code="INVALID_PRICE",
                allow_zero=False,
            )
            wire_price = raw_p

        norm_iceberg: int | None = None
        if iceberg_display_size is not None and str(iceberg_display_size).strip() != "":
            norm_iceberg = validate_positive_int(
                iceberg_display_size,
                field_name="iceberg_display_size",
                code="INVALID_ICEBERG_SIZE",
            )

        norm_track: str | None = None
        if cond_track_type is not None and str(cond_track_type).strip() != "":
            norm_track = str(cond_track_type).strip()
            if norm_track not in {c.value for c in CondTrackType}:
                raise ValidationError(
                    f"Invalid cond_track_type '{cond_track_type}'",
                    code="INVALID_COND_TRACK_TYPE",
                    hint="Use 1 (percentage), 2 (price), or 3 (fix price)",
                )

        norm_cond_value: str | None = None
        if cond_value is not None and str(cond_value).strip() != "":
            cv_dec = validate_decimal_value(
                cond_value,
                field_name="cond_value",
                code="INVALID_COND_VALUE",
                allow_zero=False,
            )
            norm_cond_value = _normalize_price_str(cv_dec)
        elif is_conditional:
            raise ValidationError(
                f"Conditional order type '{etype}' requires cond_value",
                code="MISSING_COND_VALUE",
            )

        norm_valid_days: int | None = None
        if valid_days is not None and str(valid_days).strip() != "":
            norm_valid_days = validate_positive_int(
                valid_days,
                field_name="valid_days",
                code="INVALID_VALID_DAYS",
            )

        confirm_params: dict[str, Any] = {
            "exchange_type": resolved.exchange_type,
            "stock_code": resolved.wire_code,
            "entrust_bs": side_code,
            "entrust_type": etype,
            "entrust_amount": str(qty_int),
            "entrust_price": _normalize_price_str(wire_price),
            "session_type": eff_session,
        }
        if norm_iceberg is not None:
            confirm_params["iceberg_display_size"] = str(norm_iceberg)
        if norm_track is not None:
            confirm_params["cond_track_type"] = norm_track
        if norm_cond_value is not None:
            confirm_params["cond_value"] = norm_cond_value
        if norm_valid_days is not None:
            confirm_params["valid_days"] = str(norm_valid_days)

        return {
            "resolved": resolved,
            "side_code": side_code,
            "etype": etype,
            "qty_int": qty_int,
            "wire_price": wire_price,
            "price_dec": price_dec,
            "eff_session": eff_session,
            "is_conditional": is_conditional,
            "is_market": is_market,
            "iceberg_display_size": norm_iceberg,
            "cond_track_type": norm_track,
            "cond_value": str(cond_value).strip() if cond_value is not None else None,
            "valid_days": norm_valid_days,
            "confirm_params": confirm_params,
        }

    def validate_order(
        self,
        *,
        symbol: str,
        side: str | EntrustBs,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType = EntrustType.LIMIT,
        session_type: str | SessionType | None = None,
        iceberg_display_size: int | str | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
        allow_price_deviation: bool = False,
        check_buying_power: bool = True,
        check_quote: bool = True,
        max_price_deviation_pct: float | None = None,
    ) -> OrderValidationResult:
        """Run pre-trade guardrails (symbol, halted, lot size, deviation, session, buying power)."""
        norm = self.normalize_order_request(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            iceberg_display_size=iceberg_display_size,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
        )
        resolved = norm["resolved"]
        side_code: str = norm["side_code"]
        etype: str = norm["etype"]
        qty_int: int = norm["qty_int"]
        wire_price: str = norm["wire_price"]
        price_dec: Decimal | None = norm["price_dec"]
        eff_session: str = norm["eff_session"]
        is_market: bool = norm["is_market"]

        warnings: list[str] = []
        quote: QuoteItem | None = None

        if check_quote:
            try:
                quote = self._market_service.quote(resolved.canonical)
            except ValidationError as exc:
                if exc.code == "QUOTE_UNAVAILABLE":
                    warnings.append(f"Live quote unavailable for {resolved.canonical}")
                else:
                    raise

        if quote is not None:
            if quote.is_suspended or quote.sec_status in (
                StockStatus.SUSPENDED,
                StockStatus.HALTED,
            ):
                raise ValidationError(
                    f"{resolved.canonical} is currently suspended or halted",
                    code="SUSPENDED",
                    subtype="stock_suspended",
                    details={"symbol": resolved.canonical},
                )

            # Lot-size validation (HK / SH / SZ, non-odd-lot)
            if resolved.market in ("HK", "SH", "SZ") and etype != EntrustType.ODD_LOT.value:
                eff_lot = int(quote.lot_size)
                if (
                    eff_lot <= 0
                    and resolved.market in ("SH", "SZ")
                    and side_code == EntrustBs.BUY.value
                ):
                    eff_lot = 100
                if eff_lot > 0 and qty_int % eff_lot != 0:
                    raise ValidationError(
                        f"Order quantity {qty_int} must be a multiple of lot size {eff_lot} "
                        f"for {resolved.canonical}",
                        code="INVALID_LOT_SIZE",
                        subtype="invalid_lot_size",
                        hint=(
                            f"Adjust quantity to a multiple of {eff_lot} "
                            "or use odd-lot order type (7)"
                        ),
                        details={
                            "symbol": resolved.canonical,
                            "quantity": qty_int,
                            "lot_size": eff_lot,
                        },
                    )

            # Price deviation validation (non-market orders only)
            if not is_market and price_dec is not None and not allow_price_deviation:
                if quote.last_price <= 0:
                    warnings.append(
                        f"Last price is {quote.last_price} (<= 0) for {resolved.canonical}; "
                        "skipped price deviation check"
                    )
                else:
                    dev_pct = abs(float(price_dec) - quote.last_price) / quote.last_price * 100.0
                    max_pct = (
                        self._config.max_price_deviation_pct
                        if max_price_deviation_pct is None
                        else float(max_price_deviation_pct)
                    )
                    if dev_pct > max_pct:
                        raise ValidationError(
                            f"Order price {wire_price} deviates {dev_pct:.2f}% from last price "
                            f"{quote.last_price} (limit {max_pct:.2f}%)",
                            code="PRICE_DEVIATION",
                            subtype="price_deviation_exceeded",
                            hint=(
                                "Verify price or pass allow_price_deviation=True "
                                "/ --allow-deviation"
                            ),
                            details={
                                "symbol": resolved.canonical,
                                "order_price": float(price_dec),
                                "last_price": quote.last_price,
                                "deviation_pct": round(dev_pct, 4),
                                "max_price_deviation_pct": max_pct,
                            },
                        )

        # Extended-hours eligibility check
        if eff_session in (
            SessionType.GENERAL_ORDER_YES.value,
            SessionType.COND_ORDER_US_DEFAULT_BEFOREAFTER.value,
        ) and (check_quote or check_buying_power):
            support = self._orders.query_before_and_after_support(
                resolved.exchange_type,
                resolved.wire_code,
            )
            if not support.supported:
                raise ValidationError(
                    f"{resolved.canonical} does not support extended-hours trading",
                    code="EXTENDED_HOURS_UNSUPPORTED",
                    subtype="extended_hours_unsupported",
                    details={"symbol": resolved.canonical, "session_type": eff_session},
                )

        # Buying power / max sellable check
        max_avail: float | None = None
        if check_buying_power:
            asset_price = (
                wire_price
                if not is_market
                else (str(quote.last_price) if quote is not None and quote.last_price > 0 else "0")
            )
            max_asset = self._orders.query_max_available_asset(
                resolved.exchange_type,
                resolved.wire_code,
                asset_price,
                etype,
            )
            extra = max_asset.model_extra or {}
            if side_code == EntrustBs.BUY.value:
                max_avail = _to_float_opt(
                    max_asset.long_open_available or extra.get("enableAmount")
                )
                if max_avail is not None and qty_int > max_avail:
                    raise ValidationError(
                        f"Insufficient buying power for {resolved.canonical}: "
                        f"requested {qty_int}, max available {max_avail:g}",
                        code="INSUFFICIENT_BUYING_POWER",
                        subtype="insufficient_buying_power",
                        details={
                            "symbol": resolved.canonical,
                            "requested": qty_int,
                            "max_available": max_avail,
                        },
                    )
            elif side_code == EntrustBs.SELL.value:
                max_avail = _to_float_opt(
                    max_asset.long_close_available or extra.get("enableAmount")
                )
                if max_avail is not None and qty_int > max_avail:
                    raise ValidationError(
                        f"Insufficient sellable position for {resolved.canonical}: "
                        f"requested {qty_int}, max sellable {max_avail:g}",
                        code="INSUFFICIENT_POSITION",
                        subtype="insufficient_position",
                        details={
                            "symbol": resolved.canonical,
                            "requested": qty_int,
                            "max_available": max_avail,
                        },
                    )
            elif side_code == EntrustBs.SHORT_SELL.value:
                max_avail = _to_float_opt(max_asset.short_open_available)
                if max_avail is not None and qty_int > max_avail:
                    raise ValidationError(
                        f"Insufficient short-sell capacity for {resolved.canonical}: "
                        f"requested {qty_int}, max available {max_avail:g}",
                        code="INSUFFICIENT_SHORT_POWER",
                        subtype="insufficient_short_power",
                        details={
                            "symbol": resolved.canonical,
                            "requested": qty_int,
                            "max_available": max_avail,
                        },
                    )
            elif side_code == EntrustBs.SHORT_BUY.value:
                max_avail = _to_float_opt(max_asset.short_close_available)
                if max_avail is not None and qty_int > max_avail:
                    raise ValidationError(
                        f"Insufficient short-cover quantity for {resolved.canonical}: "
                        f"requested {qty_int}, max available {max_avail:g}",
                        code="INSUFFICIENT_SHORT_CLOSE",
                        subtype="insufficient_short_close",
                        details={
                            "symbol": resolved.canonical,
                            "requested": qty_int,
                            "max_available": max_avail,
                        },
                    )

        est_val: float | None = None
        if not is_market and price_dec is not None:
            est_val = round(float(price_dec) * qty_int, 4)
        elif quote is not None and quote.last_price > 0:
            est_val = round(quote.last_price * qty_int, 4)

        wire_params: dict[str, Any] = {
            "exchange_type": resolved.exchange_type,
            "stock_code": resolved.wire_code,
            "entrust_bs": side_code,
            "entrust_type": etype,
            "entrust_amount": qty_int,
            "entrust_price": wire_price,
            "session_type": eff_session,
        }
        if norm["iceberg_display_size"] is not None:
            wire_params["iceberg_display_size"] = norm["iceberg_display_size"]
        if norm["cond_track_type"] is not None:
            wire_params["cond_track_type"] = norm["cond_track_type"]
        if norm["cond_value"] is not None:
            wire_params["cond_value"] = norm["cond_value"]
        if norm["valid_days"] is not None:
            wire_params["valid_days"] = norm["valid_days"]

        return OrderValidationResult(
            valid=True,
            symbol=resolved.canonical,
            wire_code=resolved.wire_code,
            market=resolved.market,
            exchange_type=resolved.exchange_type,
            side=side_code,
            entrust_type=etype,
            quantity=qty_int,
            price=wire_price,
            session_type=eff_session,
            estimated_value=est_val,
            last_price=quote.last_price if quote is not None else None,
            lot_size=quote.lot_size if quote is not None else None,
            max_available=max_avail,
            warnings=warnings,
            wire_params=wire_params,
        )

    def preview_mutation(
        self,
        action: str,
        params: dict[str, Any],
        *,
        summary: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
        ttl_seconds: int = DEFAULT_CONFIRM_TTL_SECONDS,
    ) -> MutationPreview:
        """Create a generic MutationPreview with a cross-process confirm_token."""
        token, expires_at = self.issue_confirm_token(
            action,
            params,
            ttl_seconds=ttl_seconds,
        )
        return MutationPreview(
            dry_run=True,
            action=action,
            risk="high-risk-write",
            confirm_token=token,
            expires_at=expires_at,
            ttl_seconds=ttl_seconds,
            summary=summary if summary is not None else dict(params),
            warnings=list(warnings) if warnings else [],
        )

    def preview_order(
        self,
        *,
        symbol: str,
        side: str | EntrustBs,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType = EntrustType.LIMIT,
        session_type: str | SessionType | None = None,
        iceberg_display_size: int | str | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
        allow_price_deviation: bool = False,
        check_buying_power: bool = True,
        check_quote: bool = True,
        ttl_seconds: int = DEFAULT_CONFIRM_TTL_SECONDS,
        action: str = "order.place",
    ) -> MutationPreview:
        """Validate an order and generate a dry-run preview with confirm_token."""
        norm = self.normalize_order_request(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            iceberg_display_size=iceberg_display_size,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
        )
        validation = self.validate_order(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            iceberg_display_size=iceberg_display_size,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
        )
        return self.preview_mutation(
            action,
            norm["confirm_params"],
            summary=validation.model_dump(exclude={"warnings", "wire_params"}),
            warnings=validation.warnings,
            ttl_seconds=ttl_seconds,
        )

    def _normalize_modify_params(
        self,
        *,
        order_id: str,
        symbol: str,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType | None = None,
        session_type: str | SessionType | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not order_id.strip():
            raise ValidationError("order_id is required", code="MISSING_ORDER_ID")
        resolved = parse_symbol(symbol)
        if resolved.exchange_type is None:
            raise ValidationError(
                "Use futures modify for futures contracts", code="USE_FUTURES_API"
            )
        qty_int = validate_positive_int(
            quantity,
            field_name="quantity",
            code="INVALID_QUANTITY",
        )

        etype = normalize_entrust_type(entrust_type) if entrust_type is not None else None
        confirm_params: dict[str, Any] = {
            "order_id": order_id.strip(),
            "exchange_type": resolved.exchange_type,
            "stock_code": resolved.wire_code,
            "entrust_amount": str(qty_int),
        }
        wire_kwargs: dict[str, Any] = {
            "exchange_type": resolved.exchange_type,
            "entrust_id": order_id.strip(),
            "stock_code": resolved.wire_code,
            "entrust_amount": qty_int,
        }
        if price is not None:
            price_dec = validate_decimal_value(
                price,
                field_name="Order price",
                code="INVALID_PRICE",
                allow_zero=False,
            )
            confirm_params["entrust_price"] = _normalize_price_str(price_dec)
            wire_kwargs["entrust_price"] = str(price).strip()
        if etype is not None:
            confirm_params["entrust_type"] = etype
            wire_kwargs["entrust_type"] = etype
        if session_type is not None and str(session_type).strip() != "":
            confirm_params["session_type"] = str(session_type).strip()
            wire_kwargs["session_type"] = str(session_type).strip()
        if cond_track_type is not None and str(cond_track_type).strip() != "":
            confirm_params["cond_track_type"] = str(cond_track_type).strip()
            wire_kwargs["cond_track_type"] = str(cond_track_type).strip()
        if cond_value is not None:
            cv_dec = validate_decimal_value(
                cond_value,
                field_name="cond_value",
                code="INVALID_COND_VALUE",
                allow_zero=False,
            )
            confirm_params["cond_value"] = _normalize_price_str(cv_dec)
            wire_kwargs["cond_value"] = str(cond_value).strip()
        if valid_days is not None:
            vd_int = validate_positive_int(
                valid_days,
                field_name="valid_days",
                code="INVALID_VALID_DAYS",
            )
            confirm_params["valid_days"] = str(vd_int)
            wire_kwargs["valid_days"] = vd_int

        return confirm_params, wire_kwargs

    def preview_modify(
        self,
        *,
        order_id: str,
        symbol: str,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType | None = None,
        session_type: str | SessionType | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
        ttl_seconds: int = DEFAULT_CONFIRM_TTL_SECONDS,
        action: str = "order.modify",
    ) -> MutationPreview:
        """Preview an order modification and issue a cross-process confirm_token."""
        confirm_params, _ = self._normalize_modify_params(
            order_id=order_id,
            symbol=symbol,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
        )
        return self.preview_mutation(
            action,
            confirm_params,
            summary=confirm_params,
            ttl_seconds=ttl_seconds,
        )

    def _normalize_cancel_params(
        self,
        *,
        order_id: str,
        symbol: str,
        quantity: int | str | None = None,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not order_id.strip():
            raise ValidationError("order_id is required", code="MISSING_ORDER_ID")
        resolved = parse_symbol(symbol)
        if resolved.exchange_type is None:
            raise ValidationError(
                "Use futures cancel for futures contracts", code="USE_FUTURES_API"
            )

        etype = normalize_entrust_type(entrust_type) if entrust_type is not None else None
        confirm_params: dict[str, Any] = {
            "order_id": order_id.strip(),
            "exchange_type": resolved.exchange_type,
            "stock_code": resolved.wire_code,
        }
        wire_kwargs: dict[str, Any] = {
            "entrust_id": order_id.strip(),
            "exchange_type": resolved.exchange_type,
            "stock_code": resolved.wire_code,
        }
        if quantity is not None:
            qty_int = validate_positive_int(
                quantity,
                field_name="quantity",
                code="INVALID_QUANTITY",
            )
            confirm_params["entrust_amount"] = str(qty_int)
            wire_kwargs["entrust_amount"] = qty_int
        if price is not None:
            price_dec = validate_decimal_value(
                price,
                field_name="Order price",
                code="INVALID_PRICE",
                allow_zero=False,
            )
            confirm_params["entrust_price"] = _normalize_price_str(price_dec)
            wire_kwargs["entrust_price"] = str(price).strip()
        if etype is not None:
            confirm_params["entrust_type"] = etype
            wire_kwargs["entrust_type"] = etype

        return confirm_params, wire_kwargs

    def preview_cancel(
        self,
        *,
        order_id: str,
        symbol: str,
        quantity: int | str | None = None,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType | None = None,
        ttl_seconds: int = DEFAULT_CONFIRM_TTL_SECONDS,
        action: str = "order.cancel",
    ) -> MutationPreview:
        """Preview an order cancellation and issue a cross-process confirm_token."""
        confirm_params, _ = self._normalize_cancel_params(
            order_id=order_id,
            symbol=symbol,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
        )
        return self.preview_mutation(
            action,
            confirm_params,
            summary=confirm_params,
            ttl_seconds=ttl_seconds,
        )

    def place_order(
        self,
        *,
        symbol: str,
        side: str | EntrustBs,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType = EntrustType.LIMIT,
        session_type: str | SessionType | None = None,
        iceberg_display_size: int | str | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
        allow_price_deviation: bool = False,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
        action: str = "order.place",
    ) -> EntrustResult | MutationPreview:
        """Validate and place a regular or conditional order (or preview on dry_run=True)."""
        norm = self.normalize_order_request(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            iceberg_display_size=iceberg_display_size,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
        )
        if confirm_token is not None and not dry_run:
            self.verify_confirm_token(confirm_token, action, norm["confirm_params"])

        validation = self.validate_order(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            iceberg_display_size=iceberg_display_size,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
        )
        if dry_run:
            return self.preview_mutation(
                action,
                norm["confirm_params"],
                summary=validation.model_dump(exclude={"warnings", "wire_params"}),
                warnings=validation.warnings,
            )

        return self._orders.place_order(**validation.wire_params)

    def buy_limit(
        self,
        symbol: str,
        quantity: int | str,
        price: str | float | Decimal,
        *,
        session_type: str | SessionType = SessionType.GENERAL_ORDER_NO,
        allow_price_deviation: bool = False,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a limit buy order."""
        return self.place_order(
            symbol=symbol,
            side=EntrustBs.BUY,
            quantity=quantity,
            price=price,
            entrust_type=EntrustType.LIMIT,
            session_type=session_type,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def sell_limit(
        self,
        symbol: str,
        quantity: int | str,
        price: str | float | Decimal,
        *,
        session_type: str | SessionType = SessionType.GENERAL_ORDER_NO,
        allow_price_deviation: bool = False,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a limit sell order."""
        return self.place_order(
            symbol=symbol,
            side=EntrustBs.SELL,
            quantity=quantity,
            price=price,
            entrust_type=EntrustType.LIMIT,
            session_type=session_type,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def buy_market(
        self,
        symbol: str,
        quantity: int | str,
        *,
        session_type: str | SessionType = SessionType.GENERAL_ORDER_NO,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a market buy order."""
        return self.place_order(
            symbol=symbol,
            side=EntrustBs.BUY,
            quantity=quantity,
            price="",
            entrust_type=EntrustType.MARKET,
            session_type=session_type,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def sell_market(
        self,
        symbol: str,
        quantity: int | str,
        *,
        session_type: str | SessionType = SessionType.GENERAL_ORDER_NO,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a market sell order."""
        return self.place_order(
            symbol=symbol,
            side=EntrustBs.SELL,
            quantity=quantity,
            price="",
            entrust_type=EntrustType.MARKET,
            session_type=session_type,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def place_stop_profit(
        self,
        symbol: str,
        quantity: int | str,
        trigger_price: str | float | Decimal,
        *,
        limit_price: str | float | Decimal | None = None,
        side: str | EntrustBs = EntrustBs.SELL,
        session_type: str | SessionType = SessionType.COND_ORDER_DEFAULT,
        cond_track_type: str | CondTrackType = CondTrackType.PRICE,
        valid_days: int | None = None,
        allow_price_deviation: bool = True,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a conditional take-profit order."""
        etype = (
            EntrustType.COND_STOP_PROFIT_POINT
            if limit_price is not None
            else EntrustType.COND_STOP_PROFIT_MARKET
        )
        return self.place_order(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=limit_price,
            entrust_type=etype,
            session_type=session_type,
            cond_track_type=cond_track_type,
            cond_value=trigger_price,
            valid_days=valid_days,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def place_stop_loss(
        self,
        symbol: str,
        quantity: int | str,
        trigger_price: str | float | Decimal,
        *,
        limit_price: str | float | Decimal | None = None,
        side: str | EntrustBs = EntrustBs.SELL,
        session_type: str | SessionType = SessionType.COND_ORDER_DEFAULT,
        cond_track_type: str | CondTrackType = CondTrackType.PRICE,
        valid_days: int | None = None,
        allow_price_deviation: bool = True,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a conditional stop-loss order."""
        etype = (
            EntrustType.COND_STOP_LOSS_POINT
            if limit_price is not None
            else EntrustType.COND_STOP_LOSS_MARKET
        )
        return self.place_order(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=limit_price,
            entrust_type=etype,
            session_type=session_type,
            cond_track_type=cond_track_type,
            cond_value=trigger_price,
            valid_days=valid_days,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def place_trailing_stop(
        self,
        symbol: str,
        quantity: int | str,
        trail_value: str | float | Decimal,
        *,
        cond_track_type: str | CondTrackType = CondTrackType.PERCENTAGE,
        limit_price: str | float | Decimal | None = None,
        side: str | EntrustBs = EntrustBs.SELL,
        session_type: str | SessionType = SessionType.COND_ORDER_DEFAULT,
        valid_days: int | None = None,
        allow_price_deviation: bool = True,
        check_buying_power: bool = True,
        check_quote: bool = True,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> EntrustResult | MutationPreview:
        """Place (or preview) a conditional trailing stop-loss order."""
        etype = (
            EntrustType.COND_TRACK_STOP_LOSS_POINT
            if limit_price is not None
            else EntrustType.COND_TRACK_STOP_LOSS_MARKET
        )
        return self.place_order(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=limit_price,
            entrust_type=etype,
            session_type=session_type,
            cond_track_type=cond_track_type,
            cond_value=trail_value,
            valid_days=valid_days,
            allow_price_deviation=allow_price_deviation,
            check_buying_power=check_buying_power,
            check_quote=check_quote,
            dry_run=dry_run,
            confirm_token=confirm_token,
        )

    def modify_order(
        self,
        order_id: str,
        symbol: str,
        quantity: int | str,
        price: str | float | Decimal | None = None,
        *,
        entrust_type: str | EntrustType | None = None,
        session_type: str | SessionType | None = None,
        cond_track_type: str | CondTrackType | None = None,
        cond_value: str | float | Decimal | None = None,
        valid_days: int | str | None = None,
        dry_run: bool = False,
        confirm_token: str | None = None,
        action: str = "order.modify",
    ) -> EntrustResult | MutationPreview:
        """Modify an existing order (or preview on dry_run=True)."""
        confirm_params, wire_kwargs = self._normalize_modify_params(
            order_id=order_id,
            symbol=symbol,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
            session_type=session_type,
            cond_track_type=cond_track_type,
            cond_value=cond_value,
            valid_days=valid_days,
        )
        if confirm_token is not None and not dry_run:
            self.verify_confirm_token(confirm_token, action, confirm_params)
        if dry_run:
            return self.preview_mutation(action, confirm_params, summary=confirm_params)
        return self._orders.modify_order(**wire_kwargs)

    def cancel_order(
        self,
        order_id: str,
        symbol: str,
        *,
        quantity: int | str | None = None,
        price: str | float | Decimal | None = None,
        entrust_type: str | EntrustType | None = None,
        dry_run: bool = False,
        confirm_token: str | None = None,
        action: str = "order.cancel",
    ) -> EntrustResult | MutationPreview:
        """Cancel a single order (or preview on dry_run=True)."""
        confirm_params, wire_kwargs = self._normalize_cancel_params(
            order_id=order_id,
            symbol=symbol,
            quantity=quantity,
            price=price,
            entrust_type=entrust_type,
        )
        if confirm_token is not None and not dry_run:
            self.verify_confirm_token(confirm_token, action, confirm_params)
        if dry_run:
            return self.preview_mutation(action, confirm_params, summary=confirm_params)
        return self._orders.cancel_order(**wire_kwargs)

    def cancel_all_open_orders(
        self,
        markets: str | Sequence[str] | None = None,
        *,
        symbol: str | None = None,
        dry_run: bool = False,
        confirm_token: str | None = None,
        action: str = "order.cancel_all",
    ) -> dict[str, Any] | MutationPreview:
        """Cancel all open orders across markets (optionally filtered by symbol)."""
        market_list = normalize_markets(markets)
        resolved_sym = parse_symbol(symbol) if symbol else None
        confirm_params: dict[str, Any] = {
            "markets": market_list,
            "symbol": resolved_sym.canonical if resolved_sym else None,
        }
        if confirm_token is not None and not dry_run:
            self.verify_confirm_token(confirm_token, action, confirm_params)

        open_orders = self._portfolio_service.all_open_orders(market_list)
        if resolved_sym is not None:
            open_orders = [
                o
                for o in open_orders
                if o.stock_code.strip().upper() in (
                    resolved_sym.wire_code.upper(),
                    resolved_sym.canonical.upper(),
                )
            ]

        if dry_run:
            preview_orders = [
                {
                    "entrust_id": o.entrust_id,
                    "stock_code": o.stock_code,
                    "exchange_type": o.exchange_type,
                    "entrust_bs": o.entrust_bs,
                    "entrust_amount": o.entrust_amount,
                    "entrust_price": o.entrust_price,
                }
                for o in open_orders
            ]
            return self.preview_mutation(
                action,
                confirm_params,
                summary={
                    "markets": market_list,
                    "symbol": resolved_sym.canonical if resolved_sym else None,
                    "open_orders_count": len(preview_orders),
                    "open_orders": preview_orders,
                },
            )

        by_exchange: dict[str, list[str]] = {}
        for o in open_orders:
            if not o.entrust_id:
                continue
            ex = o.exchange_type or (
                resolved_sym.exchange_type
                if resolved_sym
                else market_to_exchange_type(market_list[0])
            )
            if ex:
                by_exchange.setdefault(ex, []).append(o.entrust_id)

        results: dict[str, BatchCancelResult] = {}
        total_cancelled = 0
        for ex, ids in by_exchange.items():
            res = self._orders.batch_cancel_orders(ex, ids)
            results[ex] = res
            succ = res.success_entrust_id or (res.model_extra or {}).get("successEntrustIds", [])
            total_cancelled += len(succ) if isinstance(succ, list) else 0

        return {
            "markets": market_list,
            "symbol": resolved_sym.canonical if resolved_sym else None,
            "targeted_count": sum(len(v) for v in by_exchange.values()),
            "cancelled_count": total_cancelled,
            "results": {k: v.model_dump() for k, v in results.items()},
        }

    def reconcile_orders(
        self,
        market: str,
        *,
        order_id: str | None = None,
    ) -> ReconcileResult:
        """Query today's orders, executions, and conditional orders for reconciliation."""
        mkt_list = normalize_markets([market])
        mkt = mkt_list[0]
        ex = market_to_exchange_type(mkt)
        orders = self._orders.query_all_real_entrust_list(ex)
        deliveries = self._orders.query_all_real_deliver_list(ex)
        conds = self._orders.query_all_real_cond_order_list(ex)
        if order_id is not None:
            orders = [o for o in orders if o.entrust_id == order_id]
            deliveries = [d for d in deliveries if d.entrust_id == order_id]
        return ReconcileResult(
            market=mkt,
            exchange_type=ex,
            order_id=order_id,
            orders=orders,
            executions=deliveries,
            conditional_orders=conds,
        )


__all__ = [
    "CONDITIONAL_ENTRUST_TYPES",
    "CONDITIONAL_SESSION_TYPES",
    "DEFAULT_CONFIRM_TTL_SECONDS",
    "MARKET_ENTRUST_TYPES",
    "ORDER_TYPE_ALIASES",
    "REGULAR_SESSION_TYPES",
    "MutationPreview",
    "OrderValidationResult",
    "ReconcileResult",
    "TradingService",
    "canonical_confirm_json",
    "normalize_entrust_type",
    "normalize_price_str",
    "normalize_side",
    "validate_decimal_value",
    "validate_positive_int",
]
