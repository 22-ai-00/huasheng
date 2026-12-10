"""Unified HuashengClient facade combining raw APIs, push streaming, and high-level services."""

from __future__ import annotations

import contextlib
import socket
from collections.abc import Callable
from typing import Any

from huasheng.api.account import AccountAPI
from huasheng.api.algo import AlgoAPI
from huasheng.api.common import CommonAPI
from huasheng.api.futures import FuturesAPI
from huasheng.api.market import MarketAPI
from huasheng.api.orders import OrdersAPI
from huasheng.api.session import SessionAPI
from huasheng.config import HuashengConfig
from huasheng.push import PushEvent, TcpPushClient
from huasheng.services.market import MarketService
from huasheng.services.portfolio import PortfolioService
from huasheng.services.trading import TradingService
from huasheng.transport import GatewayTransport


class HuashengClient:
    """Unified synchronous client facade for Huasheng OpenAPI Gateway."""

    def __init__(
        self,
        config: HuashengConfig | None = None,
        *,
        transport: GatewayTransport | None = None,
    ) -> None:
        self.config = config or (
            transport.config if transport is not None else HuashengConfig.load()
        )
        self._owns_transport = transport is None
        self.transport = transport if transport is not None else GatewayTransport(self.config)

        # Raw official domain APIs (all 54 HTTP routes)
        self.common = CommonAPI(self.transport)
        self.session = SessionAPI(self.transport, self.config)
        self.account = AccountAPI(self.transport)
        self.market = MarketAPI(self.transport)
        self.orders = OrdersAPI(self.transport)
        self.algo = AlgoAPI(self.transport)
        self.futures = FuturesAPI(self.transport)

        # High-level convenience services
        self.market_service = MarketService(self.market, self.config)
        self.portfolio_service = PortfolioService(
            self.account,
            self.orders,
            self.common,
            self.market_service,
        )
        self.trading_service = TradingService(
            self.orders,
            self.market_service,
            self.portfolio_service,
            self.config,
        )

        self._push_client: TcpPushClient | None = None

    @property
    def push(self) -> TcpPushClient:
        """Lazily instantiated `TcpPushClient` bound to this client's config."""
        if self._push_client is None:
            self._push_client = TcpPushClient(self.config)
        return self._push_client

    def create_push_client(
        self,
        *,
        on_event: Callable[[PushEvent], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        max_queue_size: int = 10000,
        heartbeat_interval: float = 10.0,
        verify_push_signature: bool | None = None,
        platform_public_key: str | None = None,
    ) -> TcpPushClient:
        """Create a dedicated `TcpPushClient` with custom callbacks or options."""
        return TcpPushClient(
            self.config,
            on_event=on_event,
            on_error=on_error,
            max_queue_size=max_queue_size,
            heartbeat_interval=heartbeat_interval,
            verify_push_signature=verify_push_signature,
            platform_public_key=platform_public_key,
        )

    def _check_tcp_endpoint(self, port: int, timeout: float) -> bool:
        try:
            with socket.create_connection((self.config.host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def health_check(self, *, timeout: float = 1.5) -> dict[str, Any]:
        """Inspect HTTP and TCP Gateway port reachability."""
        http_ok = self._check_tcp_endpoint(self.config.http_port, timeout)
        tcp_ok = self._check_tcp_endpoint(self.config.tcp_port, timeout)
        return {
            "host": self.config.host,
            "http_port": self.config.http_port,
            "tcp_port": self.config.tcp_port,
            "env": self.config.env,
            "http_reachable": http_ok,
            "tcp_reachable": tcp_ok,
            "healthy": http_ok,
        }

    def is_healthy(self, *, check_tcp: bool = False, timeout: float = 1.5) -> bool:
        """Return True if Gateway HTTP port (and optionally TCP port) is reachable."""
        http_ok = self._check_tcp_endpoint(self.config.http_port, timeout)
        if not http_ok:
            return False
        if check_tcp:
            return self._check_tcp_endpoint(self.config.tcp_port, timeout)
        return True

    def close(self) -> None:
        """Close owned push stream and HTTP transport resources."""
        if self._push_client is not None:
            with contextlib.suppress(Exception):
                self._push_client.close()
            self._push_client = None
        if self._owns_transport:
            self.transport.close()

    def __enter__(self) -> HuashengClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


__all__ = ["HuashengClient"]
