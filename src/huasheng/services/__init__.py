"""High-level convenience services for market data, portfolio aggregation, and trading."""

from __future__ import annotations

from huasheng.services.market import (
    MarketService,
    QuoteBatchResult,
    QuoteItem,
    compute_quote_item,
    resolve_mkt_tm_type,
)
from huasheng.services.portfolio import (
    MarketAccountSummary,
    PortfolioPosition,
    PortfolioService,
    PortfolioSummary,
    normalize_currency,
    normalize_markets,
)
from huasheng.services.trading import (
    MutationPreview,
    OrderValidationResult,
    ReconcileResult,
    TradingService,
    canonical_confirm_json,
    normalize_entrust_type,
    normalize_side,
)

__all__ = [
    "MarketAccountSummary",
    "MarketService",
    "MutationPreview",
    "OrderValidationResult",
    "PortfolioPosition",
    "PortfolioService",
    "PortfolioSummary",
    "QuoteBatchResult",
    "QuoteItem",
    "ReconcileResult",
    "TradingService",
    "canonical_confirm_json",
    "compute_quote_item",
    "normalize_currency",
    "normalize_entrust_type",
    "normalize_markets",
    "normalize_side",
    "resolve_mkt_tm_type",
]
