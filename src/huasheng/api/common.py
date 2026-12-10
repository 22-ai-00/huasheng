"""Common base API class and FX rate query endpoint."""

from __future__ import annotations

from typing import Any

from huasheng.constants import RateType, Routes
from huasheng.models.common import extract_dict
from huasheng.transport import GatewayTransport


class BaseAPI:
    """Shared base class for synchronous Gateway domain API wrappers."""

    def __init__(self, transport: GatewayTransport) -> None:
        self._transport = transport

    def _post(
        self,
        route: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        return self._transport.post(route, params, timeout=timeout)


class CommonAPI(BaseAPI):
    """Common configuration & FX rate endpoints (`/hs/*`)."""

    def query_rate_list(
        self,
        rate_type: str | RateType = RateType.EXCHANGE,
    ) -> dict[str, dict[str, str]]:
        """Query HKD/USD/CNY exchange rates (`POST /hs/rate/queryList`)."""
        raw = self._post(Routes.HS_QUERY_RATE_LIST, {"rateType": str(rate_type)})
        data = extract_dict(raw)
        result: dict[str, dict[str, str]] = {}
        for base_ccy, quotes in data.items():
            if isinstance(quotes, dict):
                result[str(base_ccy)] = {
                    str(quote_ccy): str(rate_val) for quote_ccy, rate_val in quotes.items()
                }
        return result


__all__ = [
    "BaseAPI",
    "CommonAPI",
]
