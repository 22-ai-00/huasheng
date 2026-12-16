"""Configuration loading, saving, environment precedence, and path resolution."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from huasheng.constants import (
    DEFAULT_HOST,
    DEFAULT_HTTP_PORT,
    DEFAULT_MAX_PRICE_DEVIATION_PCT,
    DEFAULT_READ_RETRIES,
    DEFAULT_TCP_PORT,
    DEFAULT_TIMEOUT,
    DEFAULT_TRADE_AES_KEY,
)
from huasheng.crypto import redact_secrets
from huasheng.errors import ConfigError


def resolve_config_path(config_file: str | Path | None = None) -> Path:
    """Resolve config.toml path honoring explicit arg > HUASHENG_CONFIG_FILE > XDG_CONFIG_HOME."""
    if config_file is not None:
        return Path(config_file).expanduser()
    env_path = os.environ.get("HUASHENG_CONFIG_FILE")
    if env_path:
        return Path(env_path).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "huasheng" / "config.toml"


def resolve_state_dir(state_dir: str | Path | None = None) -> Path:
    """Resolve state directory honoring explicit arg > HUASHENG_STATE_DIR > XDG_STATE_HOME."""
    if state_dir is not None:
        return Path(state_dir).expanduser()
    env_dir = os.environ.get("HUASHENG_STATE_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return base / "huasheng"


def _parse_bool(raw: str, name: str) -> bool:
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"Invalid boolean value '{raw}' for {name}")


def _parse_int(raw: str, name: str) -> int:
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"Invalid integer value '{raw}' for {name}") from exc


def _parse_float(raw: str, name: str) -> float:
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"Invalid float value '{raw}' for {name}") from exc


def _toml_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class HuashengConfig(BaseModel):
    """Runtime configuration for Huasheng OpenAPI Gateway client & CLI."""

    host: str = Field(default=DEFAULT_HOST)
    http_port: int = Field(default=DEFAULT_HTTP_PORT, ge=1, le=65535)
    tcp_port: int = Field(default=DEFAULT_TCP_PORT, ge=1, le=65535)
    env: Literal["prod", "test"] = Field(default="prod")
    timeout: float = Field(default=DEFAULT_TIMEOUT, gt=0.0)
    read_retries: int = Field(default=DEFAULT_READ_RETRIES, ge=0, le=10)
    trade_pin: str | None = Field(default=None)
    trade_aes_key: str = Field(default=DEFAULT_TRADE_AES_KEY)
    verify_push_signature: bool = Field(default=False)
    platform_public_key: str | None = Field(default=None)
    auto_subscribe: bool = Field(default=True)
    auto_trade_login: bool = Field(default=True)
    max_price_deviation_pct: float = Field(default=DEFAULT_MAX_PRICE_DEVIATION_PCT, gt=0.0)
    config_file: Path | None = Field(default=None, exclude=True)
    state_dir: Path | None = Field(default=None, exclude=True)

    @property
    def base_http_url(self) -> str:
        return f"http://{self.host}:{self.http_port}"

    @classmethod
    def load(
        cls,
        *,
        config_file: str | Path | None = None,
        state_dir: str | Path | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> HuashengConfig:
        """Load config with precedence: overrides > env vars > config.toml > defaults."""
        resolved_cfg = resolve_config_path(config_file)
        resolved_state = resolve_state_dir(state_dir)

        data: dict[str, Any] = {}
        if resolved_cfg.exists():
            try:
                raw_bytes = resolved_cfg.read_bytes()
                parsed = tomllib.loads(raw_bytes.decode("utf-8"))
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                raise ConfigError(
                    f"Failed to load config file '{resolved_cfg}': {exc}",
                    details={"path": str(resolved_cfg)},
                ) from exc
            if "huasheng" in parsed and isinstance(parsed["huasheng"], dict):
                data.update(parsed["huasheng"])
            else:
                data.update(parsed)

        env_map: dict[str, Any] = {}
        if "HUASHENG_HOST" in os.environ and os.environ["HUASHENG_HOST"].strip():
            env_map["host"] = os.environ["HUASHENG_HOST"].strip()
        if "HUASHENG_HTTP_PORT" in os.environ and os.environ["HUASHENG_HTTP_PORT"].strip():
            env_map["http_port"] = _parse_int(
                os.environ["HUASHENG_HTTP_PORT"], "HUASHENG_HTTP_PORT"
            )
        if "HUASHENG_TCP_PORT" in os.environ and os.environ["HUASHENG_TCP_PORT"].strip():
            env_map["tcp_port"] = _parse_int(
                os.environ["HUASHENG_TCP_PORT"], "HUASHENG_TCP_PORT"
            )
        if "HUASHENG_ENV" in os.environ and os.environ["HUASHENG_ENV"].strip():
            env_map["env"] = os.environ["HUASHENG_ENV"].strip().lower()
        if "HUASHENG_TIMEOUT" in os.environ and os.environ["HUASHENG_TIMEOUT"].strip():
            env_map["timeout"] = _parse_float(
                os.environ["HUASHENG_TIMEOUT"], "HUASHENG_TIMEOUT"
            )
        if "HUASHENG_READ_RETRIES" in os.environ and os.environ["HUASHENG_READ_RETRIES"].strip():
            env_map["read_retries"] = _parse_int(
                os.environ["HUASHENG_READ_RETRIES"], "HUASHENG_READ_RETRIES"
            )
        if "HUASHENG_TRADE_PIN" in os.environ and os.environ["HUASHENG_TRADE_PIN"]:
            env_map["trade_pin"] = os.environ["HUASHENG_TRADE_PIN"]
        if "HUASHENG_TRADE_AES_KEY" in os.environ and os.environ["HUASHENG_TRADE_AES_KEY"].strip():
            env_map["trade_aes_key"] = os.environ["HUASHENG_TRADE_AES_KEY"].strip()
        if (
            "HUASHENG_VERIFY_PUSH_SIG" in os.environ
            and os.environ["HUASHENG_VERIFY_PUSH_SIG"].strip()
        ):
            env_map["verify_push_signature"] = _parse_bool(
                os.environ["HUASHENG_VERIFY_PUSH_SIG"], "HUASHENG_VERIFY_PUSH_SIG"
            )
        if (
            "HUASHENG_PLATFORM_PUBLIC_KEY" in os.environ
            and os.environ["HUASHENG_PLATFORM_PUBLIC_KEY"].strip()
        ):
            env_map["platform_public_key"] = os.environ["HUASHENG_PLATFORM_PUBLIC_KEY"].strip()
        if (
            "HUASHENG_AUTO_SUBSCRIBE" in os.environ
            and os.environ["HUASHENG_AUTO_SUBSCRIBE"].strip()
        ):
            env_map["auto_subscribe"] = _parse_bool(
                os.environ["HUASHENG_AUTO_SUBSCRIBE"], "HUASHENG_AUTO_SUBSCRIBE"
            )
        if (
            "HUASHENG_AUTO_TRADE_LOGIN" in os.environ
            and os.environ["HUASHENG_AUTO_TRADE_LOGIN"].strip()
        ):
            env_map["auto_trade_login"] = _parse_bool(
                os.environ["HUASHENG_AUTO_TRADE_LOGIN"], "HUASHENG_AUTO_TRADE_LOGIN"
            )
        if (
            "HUASHENG_MAX_PRICE_DEVIATION_PCT" in os.environ
            and os.environ["HUASHENG_MAX_PRICE_DEVIATION_PCT"].strip()
        ):
            env_map["max_price_deviation_pct"] = _parse_float(
                os.environ["HUASHENG_MAX_PRICE_DEVIATION_PCT"],
                "HUASHENG_MAX_PRICE_DEVIATION_PCT",
            )

        data.update(env_map)

        if overrides:
            for key, val in overrides.items():
                if val is not None:
                    data[key] = val

        data["config_file"] = resolved_cfg
        data["state_dir"] = resolved_state

        try:
            return cls.model_validate(data)
        except PydanticValidationError as exc:
            raise ConfigError(
                f"Invalid configuration: {exc}",
                details={"errors": exc.errors()},
            ) from exc

    def save(self, path: Path | None = None, *, include_secrets: bool = False) -> Path:
        """Persist configuration to TOML with 0700 directory and 0600 file permissions."""
        target = Path(path).expanduser() if path is not None else (
            self.config_file or resolve_config_path()
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(target.parent, 0o700)

        dump = self.model_dump(exclude_none=True)
        if not include_secrets:
            dump.pop("trade_pin", None)

        ordered_keys = [
            "host",
            "http_port",
            "tcp_port",
            "env",
            "timeout",
            "read_retries",
            "trade_aes_key",
            "verify_push_signature",
            "platform_public_key",
            "auto_subscribe",
            "auto_trade_login",
            "max_price_deviation_pct",
            "trade_pin",
        ]
        lines = ["# Huasheng OpenAPI configuration (generated by huasheng)"]
        for key in ordered_keys:
            if key in dump:
                lines.append(f"{key} = {_toml_literal(dump[key])}")
        for key, val in dump.items():
            if key not in ordered_keys:
                lines.append(f"{key} = {_toml_literal(val)}")
        content = "\n".join(lines) + "\n"

        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
        finally:
            os.chmod(target, 0o600)

        return target

    def to_redacted_dict(self) -> dict[str, Any]:
        """Return redacted dictionary safe for display/logging."""
        payload = self.model_dump()
        if self.config_file is not None:
            payload["config_file"] = str(self.config_file)
        if self.state_dir is not None:
            payload["state_dir"] = str(self.state_dir)
        res: dict[str, Any] = redact_secrets(payload)
        return res


__all__ = [
    "HuashengConfig",
    "resolve_config_path",
    "resolve_state_dir",
]
