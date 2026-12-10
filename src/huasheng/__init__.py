"""Huasheng (华盛通) OpenAPI Python SDK, convenience trading layer, and CLI."""

from __future__ import annotations

from huasheng.client import HuashengClient
from huasheng.config import HuashengConfig
from huasheng.errors import (
    AmbiguousOrderError,
    AuthError,
    ConfigError,
    ConfirmationRequiredError,
    GatewayError,
    HuashengError,
    SymbolError,
    UpstreamError,
    ValidationError,
)
from huasheng.services import MarketService, PortfolioService, TradingService
from huasheng.symbols import ResolvedSymbol, normalize_symbol, parse_symbol

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "HuashengClient",
    "HuashengConfig",
    "HuashengError",
    "ConfigError",
    "AuthError",
    "ValidationError",
    "SymbolError",
    "GatewayError",
    "UpstreamError",
    "AmbiguousOrderError",
    "ConfirmationRequiredError",
    "MarketService",
    "PortfolioService",
    "TradingService",
    "ResolvedSymbol",
    "parse_symbol",
    "normalize_symbol",
]
