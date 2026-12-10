"""Domain API wrappers covering all 54 official Huasheng OpenAPI HTTP endpoints."""

from __future__ import annotations

from huasheng.api.account import AccountAPI
from huasheng.api.algo import AlgoAPI
from huasheng.api.common import BaseAPI, CommonAPI
from huasheng.api.futures import FuturesAPI
from huasheng.api.market import MarketAPI, SecurityInput
from huasheng.api.orders import OrdersAPI
from huasheng.api.session import SessionAPI

__all__ = [
    "AccountAPI",
    "AlgoAPI",
    "BaseAPI",
    "CommonAPI",
    "FuturesAPI",
    "MarketAPI",
    "OrdersAPI",
    "SecurityInput",
    "SessionAPI",
]
