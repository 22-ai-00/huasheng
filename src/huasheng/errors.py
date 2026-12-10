"""Typed exception hierarchy for Huasheng OpenAPI."""

from __future__ import annotations

from typing import Any


class HuashengError(Exception):
    """Base exception for all Huasheng SDK and CLI errors."""

    default_error_type: str = "huasheng"
    default_subtype: str = "internal_error"
    default_exit_code: int = 1

    def __init__(
        self,
        message: str,
        *,
        error_type: str | None = None,
        subtype: str | None = None,
        code: str | None = None,
        hint: str | None = None,
        risk: str | None = None,
        action: str | None = None,
        details: dict[str, Any] | None = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_type = error_type or self.default_error_type
        self.subtype = subtype or self.default_subtype
        self.code = code
        self.hint = hint
        self.risk = risk
        self.action = action
        self.details: dict[str, Any] = dict(details) if details else {}
        self.exit_code = self.default_exit_code if exit_code is None else exit_code

    def to_dict(self) -> dict[str, Any]:
        """Serialize error into the structured CLI/AI JSON envelope error object."""
        payload: dict[str, Any] = {
            "type": self.error_type,
            "subtype": self.subtype,
            "message": self.message,
        }
        if self.code is not None:
            payload["code"] = self.code
        if self.hint is not None:
            payload["hint"] = self.hint
        if self.risk is not None:
            payload["risk"] = self.risk
        if self.action is not None:
            payload["action"] = self.action
        if self.details:
            payload["details"] = self.details
        return payload


class ConfigError(HuashengError):
    """Configuration loading, validation, or permission error."""

    default_error_type = "config"
    default_subtype = "config_error"
    default_exit_code = 1


class AuthError(HuashengError):
    """Authentication or trade login session error (e.g. Gateway code 1012)."""

    default_error_type = "authorization"
    default_subtype = "not_logged_in"
    default_exit_code = 3


class ValidationError(HuashengError):
    """Pre-trade validation, parameter, or confirmation token error."""

    default_error_type = "validation"
    default_subtype = "validation_error"
    default_exit_code = 2


class SymbolError(ValidationError):
    """Unrecognized or ambiguous stock/option/futures symbol."""

    default_error_type = "symbol"
    default_subtype = "invalid_symbol"
    default_exit_code = 2

    def __init__(
        self,
        message: str,
        *,
        symbol: str | None = None,
        suggestions: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        details = dict(kwargs.pop("details", {}) or {})
        if symbol is not None:
            details.setdefault("symbol", symbol)
        if suggestions:
            details.setdefault("suggestions", list(suggestions))
        super().__init__(message, details=details, **kwargs)
        self.symbol = symbol
        self.suggestions: list[str] = list(suggestions) if suggestions else []


class GatewayError(HuashengError):
    """Local Gateway connectivity, transport, or wire protocol framing error."""

    default_error_type = "gateway"
    default_subtype = "gateway_error"
    default_exit_code = 1


class UpstreamError(HuashengError):
    """Upstream Huasheng OpenAPI business error returned by Gateway."""

    default_error_type = "upstream"
    default_subtype = "upstream_error"
    default_exit_code = 1


class AmbiguousOrderError(GatewayError):
    """Mutation request timed out or dropped after transmission; state unknown."""

    default_error_type = "ambiguous_order"
    default_subtype = "mutation_outcome_unknown"
    default_exit_code = 1

    def __init__(
        self,
        message: str,
        *,
        route: str | None = None,
        hint: str | None = "Query real/history entrust and deliver lists before resubmitting",
        **kwargs: Any,
    ) -> None:
        details = dict(kwargs.pop("details", {}) or {})
        if route is not None:
            details.setdefault("route", route)
        super().__init__(message, hint=hint, details=details, **kwargs)
        self.route = route


class ConfirmationRequiredError(HuashengError):
    """High-risk mutating command invoked without --dry-run, --yes, or --confirm."""

    default_error_type = "confirmation"
    default_subtype = "confirmation_required"
    default_exit_code = 10

    def __init__(
        self,
        message: str = "Explicit confirmation required for high-risk trading operation",
        *,
        action: str | None = None,
        risk: str = "high-risk-write",
        hint: str = (
            "re-run with --dry-run to preview, or add --yes (or --confirm <TOKEN>) "
            "after explicit user confirmation"
        ),
        **kwargs: Any,
    ) -> None:
        super().__init__(
            message,
            risk=risk,
            action=action,
            hint=hint,
            **kwargs,
        )


__all__ = [
    "AmbiguousOrderError",
    "AuthError",
    "ConfigError",
    "ConfirmationRequiredError",
    "GatewayError",
    "HuashengError",
    "SymbolError",
    "UpstreamError",
    "ValidationError",
]
