"""Shared pytest fixtures for offline Huasheng tests."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from huasheng.config import HuashengConfig
from tests.mock_gateway import MockGateway

_HUASHENG_ENV_VARS = (
    "HUASHENG_HOST",
    "HUASHENG_HTTP_PORT",
    "HUASHENG_TCP_PORT",
    "HUASHENG_ENV",
    "HUASHENG_TIMEOUT",
    "HUASHENG_READ_RETRIES",
    "HUASHENG_TRADE_PIN",
    "HUASHENG_TRADE_AES_KEY",
    "HUASHENG_VERIFY_PUSH_SIG",
    "HUASHENG_PLATFORM_PUBLIC_KEY",
    "HUASHENG_AUTO_SUBSCRIBE",
    "HUASHENG_AUTO_TRADE_LOGIN",
    "HUASHENG_MAX_PRICE_DEVIATION_PCT",
    "HUASHENG_CONFIG_FILE",
    "HUASHENG_STATE_DIR",
    "HUASHENG_PIN_STORE_BACKEND",
    "HUASHENG_NO_IP_DETECT",
    "HUASHENG_SYSTEMD_USER_DIR",
)


@pytest.fixture(autouse=True)
def isolated_huasheng_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Isolate config and state directories into tmp_path for every test."""
    for var in _HUASHENG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)

    cfg_dir = tmp_path / "config" / "huasheng"
    state_dir = tmp_path / "state" / "huasheng"
    cfg_file = cfg_dir / "config.toml"

    monkeypatch.setenv("HUASHENG_CONFIG_FILE", str(cfg_file))
    monkeypatch.setenv("HUASHENG_STATE_DIR", str(state_dir))
    monkeypatch.setenv("HUASHENG_PIN_STORE_BACKEND", "encrypted_file")
    monkeypatch.setenv("HUASHENG_NO_IP_DETECT", "1")
    monkeypatch.setenv("HUASHENG_SYSTEMD_USER_DIR", str(tmp_path / "systemd-user"))
    return {
        "config_file": cfg_file,
        "config_dir": cfg_dir,
        "state_dir": state_dir,
    }


@pytest.fixture
def mock_gateway() -> Iterator[MockGateway]:
    """Start an in-process HTTP + TCP/Protobuf MockGateway on loopback ephemeral ports."""
    gw = MockGateway().start()
    try:
        yield gw
    finally:
        gw.close()


@pytest.fixture
def gateway_config(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> HuashengConfig:
    """Return a HuashengConfig pointed at the active MockGateway with isolated dirs."""
    return HuashengConfig(
        host=mock_gateway.host,
        http_port=mock_gateway.http_port,
        tcp_port=mock_gateway.tcp_port,
        timeout=2.0,
        read_retries=2,
        config_file=isolated_huasheng_dirs["config_file"],
        state_dir=isolated_huasheng_dirs["state_dir"],
    )


def build_clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a subprocess env inheriting PATH while preserving isolated test dirs."""
    env = dict(os.environ)
    if extra:
        env.update(extra)
    return env
