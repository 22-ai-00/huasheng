"""Resilient HTTP JSON transport for HSOpenAPIGateway (ADR-0003 compliant)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import httpx

from huasheng.config import HuashengConfig
from huasheng.constants import (
    AUTH_STATUS_CODES,
    MUTATION_ROUTES,
    TRANSIENT_STATUS_CODES,
    VALIDATION_STATUS_CODES,
    Routes,
    StatusCode,
)
from huasheng.crypto import encrypt_trade_pin, redact_secrets
from huasheng.errors import (
    AmbiguousOrderError,
    AuthError,
    GatewayError,
    HuashengError,
    UpstreamError,
    ValidationError,
)
from huasheng.pin_store import resolve_runtime_trade_pin

_CODE_RE = re.compile(r"(?<![0-9])(20033|4000[12]|200[12]|9999|10[01]\d|0000)(?![0-9])")
_LOGIN_OVERTIME_112_RE = re.compile(r"(?:^|[\s:,\[])112(?=$|[\s:,\]\u4e00-\u9fff])")


def normalize_route(route: str) -> str:
    """Ensure route begins with '/' and strip whitespace."""
    cleaned = route.strip()
    if not cleaned.startswith("/"):
        cleaned = f"/{cleaned}"
    return cleaned


def is_mutation_route(route: str) -> bool:
    """Return True if route (or Gateway route alias) is in the ADR-0003 closed mutation set."""
    norm = normalize_route(route)
    if norm in MUTATION_ROUTES:
        return True
    for suffix in ("RequestMsgType", "Request"):
        if norm.endswith(suffix):
            base = norm[: -len(suffix)]
            if base in MUTATION_ROUTES:
                return True
    return False


def _clean_params(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _clean_params(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_clean_params(item) for item in value]
    return value


def extract_error_code(err_text: str) -> str | None:
    """Extract documented numeric status code from Gateway error string."""
    if not err_text:
        return None
    match = _CODE_RE.search(err_text)
    if match:
        return match.group(1)
    if _LOGIN_OVERTIME_112_RE.search(err_text):
        return StatusCode.TRADE_LOGIN_OVERTIME.value
    return None


def map_upstream_error(err_text: str, *, route: str) -> HuashengError:
    """Map Gateway `ok: false` error text into a typed HuashengError."""
    message = err_text.strip() or f"Upstream Gateway error on {route}"
    code = extract_error_code(message)
    lowered = message.lower()

    if (
        (code is not None and code in AUTH_STATUS_CODES)
        or "未登录" in message
        or "登录超时" in message
        or "挤下线" in message
        or "交易登录" in message
        or "先登录" in message
        or "not logged in" in lowered
        or "unauthorized" in lowered
    ):
        return AuthError(
            message,
            code=code or StatusCode.NOT_LOGGED_IN.value,
            subtype="not_logged_in",
            hint="Run `huasheng auth login` or call `session.trade_login()` first",
            details={"route": route},
        )

    if (
        code in (StatusCode.BIZ_PARAM_ERROR.value, StatusCode.BIZ_PARAM_LIMIT_ERROR.value)
        or "业务参数错误" in message
        or "业务参数超过限制" in message
    ):
        err_code = code or (
            StatusCode.BIZ_PARAM_LIMIT_ERROR.value
            if "业务参数超过限制" in message
            else StatusCode.BIZ_PARAM_ERROR.value
        )
        if route in (
            Routes.TRADE_ENTRUST,
            Routes.TRADE_CHANGE_ENTRUST,
            Routes.TRADE_CANCEL_ENTRUST,
        ):
            hint = (
                "Check order business parameters against Huasheng OpenAPI rules: "
                "(1) market x entrustType support (run `huasheng order types --market <MKT>`); "
                "(2) conditional orders 31-36 are stop-profit/stop-loss/trailing-stop exit orders "
                "requiring side sell/short-close, validDays in 1-100, and valid trigger direction "
                "vs last price (not multi-day GTC dip-buy orders); "
                "(3) condTrackType (1=pct, 2=spread) applies only to trailing stops 35/36 "
                "(never send 3 on placement); "
                "(4) sessionType domain (0/1 regular vs 3/5/7 conditional); "
                "(5) price tick, lot size, or iceBergDisplaySize bounds."
            )
        else:
            hint = (
                "Verify business parameters against Huasheng OpenAPI constraints "
                "(market, code, side, type, session, range, and limits)."
            )
        return ValidationError(
            message,
            code=err_code,
            subtype="business_param_error",
            hint=hint,
            details={"route": route},
        )

    if (code is not None and code in VALIDATION_STATUS_CODES) or "参数不合法" in message:
        return ValidationError(
            message,
            code=code or StatusCode.INVALID_PARAM.value,
            subtype="invalid_parameter",
            details={"route": route},
        )

    if (
        "网络连接断开" in message
        or "waitforinit" in lowered
        or "(closed)" in lowered
        or "（closed）" in lowered
        or "10009" in message
        or "login overtime or invalid" in lowered
        or (
            code is not None
            and code
            in (
                StatusCode.SOCKET_NOT_INIT,
                StatusCode.CONNECT_FAILED,
                StatusCode.RECONNECTING,
            )
        )
    ):
        channel = "market_data" if route.startswith("/hq/") else "trade"
        hint = (
            "Market-data channel is disconnected or awaiting re-auth. Run "
            "`huasheng --format json doctor` and `huasheng gateway logs --level WARNING` "
            "to inspect upstream quote status; trade routes (`positions`, `assets`, "
            "`order list`) and `portfolio` fallback may still work."
            if channel == "market_data"
            else "Gateway upstream channel is disconnected or reconnecting. Run "
            "`huasheng --format json doctor` and `huasheng gateway logs --level WARNING`."
        )
        return UpstreamError(
            message,
            code=code or ("10009" if "10009" in message else None),
            subtype="channel_disconnected",
            hint=hint,
            details={"route": route, "channel": channel},
        )

    return UpstreamError(
        message,
        code=code,
        details={"route": route},
    )


class GatewayTransport:
    """HTTP JSON-over-POST transport for HSOpenAPIGateway with ADR-0003 safety."""

    def __init__(
        self,
        config: HuashengConfig | None = None,
        *,
        client: httpx.Client | None = None,
        async_client: httpx.AsyncClient | None = None,
        retry_backoff: float = 0.05,
    ) -> None:
        self.config = config or HuashengConfig.load()
        self._retry_backoff = max(0.0, retry_backoff)
        self._owns_client = client is None
        self._client = client
        self._owns_async_client = async_client is None
        self._async_client = async_client

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                base_url=self.config.base_http_url,
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
        return self._client

    def _get_async_client(self) -> httpx.AsyncClient:
        if self._async_client is None:
            self._async_client = httpx.AsyncClient(
                base_url=self.config.base_http_url,
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
        return self._async_client

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    async def aclose(self) -> None:
        if self._owns_async_client and self._async_client is not None:
            await self._async_client.aclose()
            self._async_client = None

    def __enter__(self) -> GatewayTransport:
        self._get_client()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _build_body(self, params: dict[str, Any] | None, timeout_sec: float) -> dict[str, Any]:
        cleaned = _clean_params(params) if params is not None else {}
        return {
            "timeout_sec": max(1, int(round(timeout_sec))),
            "params": cleaned,
        }

    def _parse_response(self, response: httpx.Response, *, route: str) -> dict[str, Any]:
        if response.status_code >= 500:
            raise GatewayError(
                f"Gateway HTTP {response.status_code} on {route}",
                code=str(response.status_code),
                details={"route": route, "status_code": response.status_code},
            )
        if response.status_code >= 400:
            raise GatewayError(
                f"Gateway HTTP {response.status_code} on {route}: {response.text[:200]}",
                code=str(response.status_code),
                details={"route": route, "status_code": response.status_code},
            )
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise GatewayError(
                f"Invalid JSON response from Gateway on {route}: {exc}",
                details={"route": route},
            ) from exc

        if not isinstance(payload, dict):
            raise GatewayError(
                f"Unexpected non-object JSON response from Gateway on {route}",
                details={"route": route},
            )
        return payload

    def _build_connect_error(
        self,
        exc: httpx.ConnectError,
        *,
        route: str,
        attempts: int,
        params: dict[str, Any] | None = None,
    ) -> GatewayError:
        details: dict[str, Any] = {
            "route": route,
            "host": self.config.host,
            "http_port": self.config.http_port,
            "attempts": attempts,
        }
        if params is not None:
            details["params"] = redact_secrets(params)
        return GatewayError(
            f"Cannot connect to HSOpenAPIGateway at {self.config.base_http_url}{route} ({exc}). "
            "Gateway may be stopped, restarting, or listening on another port.",
            code="GATEWAY_UNREACHABLE",
            subtype="connect_failed",
            hint=(
                "Run `huasheng --format json gateway status` or `huasheng --format json doctor` "
                "to inspect Gateway health; restart with `huasheng gateway start -d` or "
                "`systemctl --user status huasheng-gateway.service`."
            ),
            details=details,
        )

    def _handle_mutation_transport_error(
        self,
        exc: httpx.RequestError,
        *,
        route: str,
        params: dict[str, Any] | None,
    ) -> HuashengError:
        safe_params = redact_secrets(params or {})
        if isinstance(exc, httpx.ConnectError):
            return self._build_connect_error(
                exc,
                route=route,
                attempts=1,
                params=params or {},
            )
        return AmbiguousOrderError(
            f"Mutation request to {route} failed after transmission ({type(exc).__name__}); "
            "order execution status is unknown",
            route=route,
            details={"route": route, "params": safe_params, "error": str(exc)},
        )

    def _perform_auto_trade_login(self, pin: str, timeout: float) -> None:
        client = self._get_client()
        wire_password = encrypt_trade_pin(pin, self.config.trade_aes_key)
        body = self._build_body({"password": wire_password}, timeout)
        try:
            response = client.post(
                Routes.TRADE_LOGIN,
                json=body,
                timeout=httpx.Timeout(timeout),
            )
        except httpx.RequestError as exc:
            raise AuthError(
                f"Automatic TradeLogin failed due to gateway error: {exc}",
                code="AUTO_LOGIN_FAILED",
                subtype="auto_login_failed",
                hint="Verify HSOpenAPIGateway is running or run `huasheng auth login`.",
                details={"route": Routes.TRADE_LOGIN},
            ) from exc
        payload = self._parse_response(response, route=Routes.TRADE_LOGIN)
        if payload.get("ok") is not True:
            err_text = str(payload.get("err") or "TradeLogin failed")
            raise AuthError(
                f"Automatic TradeLogin with saved PIN failed: {err_text}",
                code="AUTO_LOGIN_FAILED",
                subtype="auto_login_failed",
                hint=(
                    "Run `huasheng auth save-pin` to update or "
                    "`huasheng auth clear-pin` to remove the saved PIN."
                ),
                details={"route": Routes.TRADE_LOGIN},
            )

    async def _aperform_auto_trade_login(self, pin: str, timeout: float) -> None:
        client = self._get_async_client()
        wire_password = encrypt_trade_pin(pin, self.config.trade_aes_key)
        body = self._build_body({"password": wire_password}, timeout)
        try:
            response = await client.post(
                Routes.TRADE_LOGIN,
                json=body,
                timeout=httpx.Timeout(timeout),
            )
        except httpx.RequestError as exc:
            raise AuthError(
                f"Automatic TradeLogin failed due to gateway error: {exc}",
                code="AUTO_LOGIN_FAILED",
                subtype="auto_login_failed",
                hint="Verify HSOpenAPIGateway is running or run `huasheng auth login`.",
                details={"route": Routes.TRADE_LOGIN},
            ) from exc
        payload = self._parse_response(response, route=Routes.TRADE_LOGIN)
        if payload.get("ok") is not True:
            err_text = str(payload.get("err") or "TradeLogin failed")
            raise AuthError(
                f"Automatic TradeLogin with saved PIN failed: {err_text}",
                code="AUTO_LOGIN_FAILED",
                subtype="auto_login_failed",
                hint=(
                    "Run `huasheng auth save-pin` to update or "
                    "`huasheng auth clear-pin` to remove the saved PIN."
                ),
                details={"route": Routes.TRADE_LOGIN},
            )

    def post_raw(
        self,
        route: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        allow_auto_login: bool = True,
    ) -> dict[str, Any]:
        """Send synchronous POST RPC and return raw `{"ok", "err", "data"}` envelope."""
        norm_route = normalize_route(route)
        eff_timeout = float(self.config.timeout if timeout is None else timeout)
        body = self._build_body(params, eff_timeout)
        mutation = is_mutation_route(norm_route)
        max_attempts = 1 if mutation else 1 + max(0, self.config.read_retries)

        client = self._get_client()
        attempt = 0
        auto_login_attempted = False

        while attempt < max_attempts:
            attempt += 1
            try:
                response = client.post(
                    norm_route,
                    json=body,
                    timeout=httpx.Timeout(eff_timeout),
                )
            except httpx.RequestError as exc:
                if mutation:
                    raise self._handle_mutation_transport_error(
                        exc, route=norm_route, params=params
                    ) from exc
                if attempt < max_attempts:
                    if self._retry_backoff > 0:
                        time.sleep(min(0.5, self._retry_backoff * attempt))
                    continue
                if isinstance(exc, httpx.ConnectError):
                    raise self._build_connect_error(
                        exc, route=norm_route, attempts=attempt
                    ) from exc
                raise GatewayError(
                    f"Gateway request error on {norm_route}: {exc}",
                    hint="Check HSOpenAPIGateway connectivity and timeout configuration",
                    details={"route": norm_route, "attempts": attempt},
                ) from exc

            if response.status_code >= 500 and not mutation and attempt < max_attempts:
                if self._retry_backoff > 0:
                    time.sleep(min(0.5, self._retry_backoff * attempt))
                continue

            payload = self._parse_response(response, route=norm_route)
            if payload.get("ok") is True:
                return payload

            err_text = str(payload.get("err") or "")
            code = extract_error_code(err_text)
            if (
                not mutation
                and code is not None
                and code in TRANSIENT_STATUS_CODES
                and attempt < max_attempts
            ):
                if self._retry_backoff > 0:
                    time.sleep(min(0.5, self._retry_backoff * attempt))
                continue

            mapped = map_upstream_error(err_text, route=norm_route)
            if (
                not mutation
                and allow_auto_login
                and not auto_login_attempted
                and self.config.auto_trade_login
                and norm_route not in (Routes.TRADE_LOGIN, Routes.TRADE_LOGOUT)
                and isinstance(mapped, AuthError)
                and mapped.subtype == "not_logged_in"
            ):
                pin, _src = resolve_runtime_trade_pin(self.config)
                if pin:
                    auto_login_attempted = True
                    self._perform_auto_trade_login(pin, eff_timeout)
                    attempt -= 1
                    continue

            raise mapped

        raise GatewayError(f"Exhausted retries for {norm_route}", details={"route": norm_route})

    def post(
        self,
        route: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        allow_auto_login: bool = True,
    ) -> Any:
        """Send synchronous POST RPC and return unwrapped `payload['data']` (or `{}`)."""
        raw = self.post_raw(
            route,
            params,
            timeout=timeout,
            allow_auto_login=allow_auto_login,
        )
        data = raw.get("data")
        return {} if data is None else data

    async def apost_raw(
        self,
        route: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        allow_auto_login: bool = True,
    ) -> dict[str, Any]:
        """Send asynchronous POST RPC and return raw `{"ok", "err", "data"}` envelope."""
        norm_route = normalize_route(route)
        eff_timeout = float(self.config.timeout if timeout is None else timeout)
        body = self._build_body(params, eff_timeout)
        mutation = is_mutation_route(norm_route)
        max_attempts = 1 if mutation else 1 + max(0, self.config.read_retries)

        client = self._get_async_client()
        attempt = 0
        auto_login_attempted = False

        while attempt < max_attempts:
            attempt += 1
            try:
                response = await client.post(
                    norm_route,
                    json=body,
                    timeout=httpx.Timeout(eff_timeout),
                )
            except httpx.RequestError as exc:
                if mutation:
                    raise self._handle_mutation_transport_error(
                        exc, route=norm_route, params=params
                    ) from exc
                if attempt < max_attempts:
                    if self._retry_backoff > 0:
                        await asyncio.sleep(min(0.5, self._retry_backoff * attempt))
                    continue
                if isinstance(exc, httpx.ConnectError):
                    raise self._build_connect_error(
                        exc, route=norm_route, attempts=attempt
                    ) from exc
                raise GatewayError(
                    f"Gateway request error on {norm_route}: {exc}",
                    hint="Check HSOpenAPIGateway connectivity and timeout configuration",
                    details={"route": norm_route, "attempts": attempt},
                ) from exc

            if response.status_code >= 500 and not mutation and attempt < max_attempts:
                if self._retry_backoff > 0:
                    await asyncio.sleep(min(0.5, self._retry_backoff * attempt))
                continue

            payload = self._parse_response(response, route=norm_route)
            if payload.get("ok") is True:
                return payload

            err_text = str(payload.get("err") or "")
            code = extract_error_code(err_text)
            if (
                not mutation
                and code is not None
                and code in TRANSIENT_STATUS_CODES
                and attempt < max_attempts
            ):
                if self._retry_backoff > 0:
                    await asyncio.sleep(min(0.5, self._retry_backoff * attempt))
                continue

            mapped = map_upstream_error(err_text, route=norm_route)
            if (
                not mutation
                and allow_auto_login
                and not auto_login_attempted
                and self.config.auto_trade_login
                and norm_route not in (Routes.TRADE_LOGIN, Routes.TRADE_LOGOUT)
                and isinstance(mapped, AuthError)
                and mapped.subtype == "not_logged_in"
            ):
                pin, _src = resolve_runtime_trade_pin(self.config)
                if pin:
                    auto_login_attempted = True
                    await self._aperform_auto_trade_login(pin, eff_timeout)
                    attempt -= 1
                    continue

            raise mapped

        raise GatewayError(f"Exhausted retries for {norm_route}", details={"route": norm_route})

    async def apost(
        self,
        route: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        allow_auto_login: bool = True,
    ) -> Any:
        """Send asynchronous POST RPC and return unwrapped `payload['data']` (or `{}`)."""
        raw = await self.apost_raw(
            route,
            params,
            timeout=timeout,
            allow_auto_login=allow_auto_login,
        )
        data = raw.get("data")
        return {} if data is None else data


__all__ = [
    "GatewayTransport",
    "extract_error_code",
    "is_mutation_route",
    "map_upstream_error",
    "normalize_route",
]
