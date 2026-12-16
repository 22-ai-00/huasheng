"""Trade session lifecycle and trade push subscription endpoints."""

from __future__ import annotations

from huasheng.api.common import BaseAPI
from huasheng.config import HuashengConfig
from huasheng.constants import Routes
from huasheng.crypto import encrypt_trade_pin
from huasheng.errors import ValidationError
from huasheng.models.common import SuccessResult
from huasheng.pin_store import resolve_runtime_trade_pin
from huasheng.transport import GatewayTransport


class SessionAPI(BaseAPI):
    """Trade login/logout and trade push subscribe/unsubscribe endpoints."""

    def __init__(
        self,
        transport: GatewayTransport,
        config: HuashengConfig | None = None,
    ) -> None:
        super().__init__(transport)
        self._config = config or transport.config

    def trade_login(
        self,
        password: str | None = None,
        *,
        is_encrypted: bool = False,
    ) -> SuccessResult:
        """Authenticate trade session (`POST /trade/TradeLogin`).

        Plaintext PINs are encrypted via AES-128-ECB + PKCS7 using `config.trade_aes_key`
        unless `is_encrypted=True`.
        """
        if password is None:
            pin, _src = resolve_runtime_trade_pin(self._config)
        else:
            pin = password
        if not pin:
            raise ValidationError(
                "Trade PIN is required for trade_login",
                code="MISSING_TRADE_PIN",
                hint="Pass password, run `huasheng auth save-pin`, or set HUASHENG_TRADE_PIN",
            )
        wire_password = (
            pin if is_encrypted else encrypt_trade_pin(pin, self._config.trade_aes_key)
        )
        raw = self._post(Routes.TRADE_LOGIN, {"password": wire_password})
        return SuccessResult.from_gateway(raw)

    def trade_logout(self) -> SuccessResult:
        """Terminate active trade session (`POST /trade/TradeLogout`)."""
        raw = self._post(Routes.TRADE_LOGOUT, {})
        return SuccessResult.from_gateway(raw)

    def trade_subscribe(self) -> SuccessResult:
        """Subscribe to trade execution push notifications (`POST /trade/TradeSubscribe`)."""
        raw = self._post(Routes.TRADE_SUBSCRIBE, {})
        return SuccessResult.from_gateway(raw)

    def trade_unsubscribe(self) -> SuccessResult:
        """Unsubscribe from trade execution push notifications (`POST /trade/TradeUnsubscribe`)."""
        raw = self._post(Routes.TRADE_UNSUBSCRIBE, {})
        return SuccessResult.from_gateway(raw)


__all__ = ["SessionAPI"]
