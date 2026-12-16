"""Offline tests for encrypted Trade PIN store and automatic read-only TradeLogin."""

from __future__ import annotations

import json
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from huasheng import HuashengClient
from huasheng.config import HuashengConfig
from huasheng.constants import EntrustBs, EntrustType, ExchangeType, Routes
from huasheng.errors import AuthError
from huasheng.pin_store import (
    PIN_ENC_FILE,
    PIN_KEY_FILE,
    clear_trade_pin,
    has_saved_trade_pin,
    load_trade_pin,
    save_trade_pin,
)
from tests.conftest import build_clean_env
from tests.mock_gateway import MockGateway


def _run_cli(
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from huasheng.cli.app import main; main()", *args],
        input=stdin_text,
        env=env or build_clean_env(),
        text=True,
        capture_output=True,
        check=False,
    )


def _get_unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_pin_store_aes_gcm_roundtrip_permissions_and_clear(
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    state_dir = isolated_huasheng_dirs["state_dir"]
    assert has_saved_trade_pin(state_dir=state_dir) == (False, None)
    assert load_trade_pin(state_dir=state_dir) == (None, None)

    info = save_trade_pin("654321", state_dir=state_dir, backend="encrypted_file")
    assert info["saved"] is True
    assert info["backend"] == "encrypted_file"

    key_path = state_dir / PIN_KEY_FILE
    enc_path = state_dir / PIN_ENC_FILE
    assert key_path.is_file()
    assert enc_path.is_file()
    assert stat.S_IMODE(state_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(enc_path.stat().st_mode) == 0o600
    assert "654321" not in enc_path.read_text(encoding="utf-8")

    assert has_saved_trade_pin(state_dir=state_dir) == (True, "encrypted_file")
    assert load_trade_pin(state_dir=state_dir) == ("654321", "encrypted_file")

    cleared = clear_trade_pin(state_dir=state_dir)
    assert cleared["cleared"] is True
    assert "encrypted_file" in cleared["backends_cleared"]
    assert not key_path.exists()
    assert not enc_path.exists()
    assert has_saved_trade_pin(state_dir=state_dir) == (False, None)


def test_cli_auth_save_pin_verify_status_clear_and_no_verify(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    flags = [
        "--format",
        "json",
        "--host",
        mock_gateway.host,
        "--port",
        str(mock_gateway.http_port),
        "--tcp-port",
        str(mock_gateway.tcp_port),
    ]

    # save-pin --pin-stdin verifies via TradeLogin and never leaks plaintext PIN
    res = _run_cli([*flags, "auth", "save-pin", "--pin-stdin"], stdin_text="123456\n")
    assert res.returncode == 0, res.stderr
    assert "123456" not in res.stdout
    assert "123456" not in res.stderr
    data = json.loads(res.stdout)["data"]
    assert data["saved"] is True
    assert data["backend"] == "encrypted_file"
    assert data["verified"] is True
    assert data["logged_in"] is True
    assert len(mock_gateway.requests_for(Routes.TRADE_LOGIN)) == 1

    # auth status shows pin_saved=True without leaking PIN
    st_res = _run_cli([*flags, "auth", "status"])
    assert st_res.returncode == 0, st_res.stderr
    assert "123456" not in st_res.stdout
    st_data = json.loads(st_res.stdout)["data"]
    assert st_data["pin_saved"] is True
    assert st_data["pin_source"] == "encrypted_file"
    assert st_data["auto_trade_login"] is True

    # clear-pin deletes stored PIN
    clr_res = _run_cli([*flags, "auth", "clear-pin"])
    assert clr_res.returncode == 0, clr_res.stderr
    assert json.loads(clr_res.stdout)["data"]["cleared"] is True

    # --no-verify works offline even when Gateway is unreachable
    closed_port = _get_unused_port()
    offline_res = _run_cli(
        [
            "--format",
            "json",
            "--host",
            "127.0.0.1",
            "--port",
            str(closed_port),
            "auth",
            "save-pin",
            "--pin-stdin",
            "--no-verify",
        ],
        stdin_text="654321\n",
    )
    assert offline_res.returncode == 0, offline_res.stderr
    assert "654321" not in offline_res.stdout
    off_data = json.loads(offline_res.stdout)["data"]
    assert off_data["saved"] is True
    assert off_data["verified"] is False
    assert off_data["logged_in"] is False


def test_auto_relogin_on_read_only_and_adr0003_mutation_guard(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    state_dir = isolated_huasheng_dirs["state_dir"]
    save_trade_pin("123456", state_dir=state_dir, backend="encrypted_file")

    flags = [
        "--format",
        "json",
        "--host",
        mock_gateway.host,
        "--port",
        str(mock_gateway.http_port),
        "--tcp-port",
        str(mock_gateway.tcp_port),
    ]

    # 1. Read-only query encountering Chinese not-logged-in error auto-logs in and succeeds!
    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_HOLDS_LIST,
        ok=False,
        err="交易相关接口都必须交易登录成功后才可以调用",
    )
    pos_res = _run_cli([*flags, "positions", "--market", "HK"])
    assert pos_res.returncode == 0, pos_res.stderr
    assert json.loads(pos_res.stdout)["ok"] is True
    assert len(mock_gateway.requests_for(Routes.TRADE_LOGIN)) == 1
    assert len(mock_gateway.requests_for(Routes.TRADE_QUERY_HOLDS_LIST)) == 2

    # 2. doctor MUST NOT silently auto-login; stays stage=need_trade_login with pin_saved=True
    mock_gateway.requests.clear()
    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_MARGIN_FUND_INFO,
        ok=False,
        err="交易相关接口都必须交易登录成功后才可以调用",
    )
    doc_res = _run_cli([*flags, "doctor"])
    assert doc_res.returncode == 0, doc_res.stderr
    doc_data = json.loads(doc_res.stdout)["data"]
    assert doc_data["stage"] == "need_trade_login"
    assert doc_data["checks"]["pin_saved"] is True
    assert len(mock_gateway.requests_for(Routes.TRADE_LOGIN)) == 0

    # 3. HUASHENG_AUTO_TRADE_LOGIN=false disables auto-relogin (exits 3 on 1012)
    mock_gateway.requests.clear()
    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_HOLDS_LIST,
        ok=False,
        err="1012 user not logged in",
    )
    disabled_env = build_clean_env({"HUASHENG_AUTO_TRADE_LOGIN": "false"})
    no_auto = _run_cli([*flags, "positions", "--market", "HK"], env=disabled_env)
    assert no_auto.returncode == 3
    assert len(mock_gateway.requests_for(Routes.TRADE_LOGIN)) == 0

    # 4. ADR-0003: mutating route MUST NEVER auto-login or retry on 1012
    mock_gateway.requests.clear()
    mock_gateway.enqueue_response(
        Routes.TRADE_ENTRUST,
        ok=False,
        err="1012 user not logged in",
    )
    cfg = HuashengConfig.load(
        overrides={
            "host": mock_gateway.host,
            "http_port": mock_gateway.http_port,
            "tcp_port": mock_gateway.tcp_port,
        }
    )
    with HuashengClient(cfg) as client, pytest.raises(AuthError):
        client.orders.place_order(
            ExchangeType.P, "AAPL", EntrustBs.BUY, EntrustType.LIMIT, 1, "200.00"
        )
    assert len(mock_gateway.requests_for(Routes.TRADE_ENTRUST)) == 1
    assert len(mock_gateway.requests_for(Routes.TRADE_LOGIN)) == 0
