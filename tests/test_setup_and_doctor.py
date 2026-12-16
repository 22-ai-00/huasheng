"""Offline tests for `huasheng --version`, `doctor`, `setup keygen`, and `setup gateway-config`."""

from __future__ import annotations

import io
import json
import os
import socket
import stat
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from huasheng import __version__
from huasheng.constants import Routes
from huasheng.crypto import load_rsa_public_key
from huasheng.errors import AuthError
from huasheng.transport import map_upstream_error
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


def test_cli_version_flag() -> None:
    for flag in ("--version", "-V"):
        res = _run_cli([flag])
        assert res.returncode == 0, res.stderr
        assert f"huasheng {__version__}" in res.stdout


def test_doctor_all_four_stages(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    closed_http = _get_unused_port()
    closed_tcp = _get_unused_port()

    # Stage 1: need_gateway_setup (nothing exists, Gateway unreachable)
    res_setup = _run_cli(
        [
            "--format",
            "json",
            "--host",
            "127.0.0.1",
            "--port",
            str(closed_http),
            "--tcp-port",
            str(closed_tcp),
            "doctor",
        ]
    )
    assert res_setup.returncode == 0, res_setup.stderr
    env_setup: dict[str, Any] = json.loads(res_setup.stdout)
    assert env_setup["ok"] is True
    assert env_setup["data"]["stage"] == "need_gateway_setup"
    assert env_setup["data"]["ready"] is False
    assert env_setup["data"]["checks"]["http_reachable"] is False
    assert env_setup["data"]["checks"]["config_exists"] is False
    assert env_setup["data"]["next_step"]["id"] == "gateway_setup"
    assert "developer_portal" in env_setup["data"]["official_links"]

    # Stage 2: need_gateway_start (config initialized, Gateway still unreachable)
    init_res = _run_cli(
        [
            "--format",
            "json",
            "config",
            "init",
            "--host",
            "127.0.0.1",
            "--http-port",
            str(closed_http),
            "--tcp-port",
            str(closed_tcp),
            "--env",
            "prod",
        ]
    )
    assert init_res.returncode == 0, init_res.stderr

    res_start = _run_cli(["--format", "json", "doctor"])
    assert res_start.returncode == 0, res_start.stderr
    env_start = json.loads(res_start.stdout)
    assert env_start["ok"] is True
    assert env_start["data"]["stage"] == "need_gateway_start"
    assert env_start["data"]["ready"] is False
    assert env_start["data"]["checks"]["config_exists"] is True
    assert env_start["data"]["next_step"]["id"] == "start_gateway"

    # Stage 3: need_trade_login (MockGateway reachable, returns 1012 not logged in)
    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_MARGIN_FUND_INFO,
        ok=False,
        err="1012: user not logged in",
    )
    res_login = _run_cli(
        [
            "--format",
            "json",
            "--host",
            mock_gateway.host,
            "--port",
            str(mock_gateway.http_port),
            "--tcp-port",
            str(mock_gateway.tcp_port),
            "doctor",
        ]
    )
    assert res_login.returncode == 0, res_login.stderr
    env_login = json.loads(res_login.stdout)
    assert env_login["ok"] is True
    assert env_login["data"]["stage"] == "need_trade_login"
    assert env_login["data"]["ready"] is False
    assert env_login["data"]["checks"]["http_reachable"] is True
    assert env_login["data"]["checks"]["logged_in"] is False
    assert env_login["data"]["checks"]["auth_reason"] == "not_logged_in"
    assert env_login["data"]["next_step"]["id"] == "trade_login"

    # Stage 4: ready (MockGateway reachable & logged in)
    res_ready = _run_cli(
        [
            "--format",
            "json",
            "--host",
            mock_gateway.host,
            "--port",
            str(mock_gateway.http_port),
            "--tcp-port",
            str(mock_gateway.tcp_port),
            "doctor",
        ]
    )
    assert res_ready.returncode == 0, res_ready.stderr
    env_ready = json.loads(res_ready.stdout)
    assert env_ready["ok"] is True
    assert env_ready["data"]["stage"] == "ready"
    assert env_ready["data"]["ready"] is True
    assert env_ready["data"]["checks"]["logged_in"] is True
    assert env_ready["data"]["next_step"]["id"] == "ready"


def test_setup_keygen_permissions_format_and_force(
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    res = _run_cli(["--format", "json", "setup", "keygen"])
    assert res.returncode == 0, res.stderr
    assert "BEGIN PRIVATE KEY" not in res.stdout
    assert "BEGIN PRIVATE KEY" not in res.stderr

    envelope = json.loads(res.stdout)
    assert envelope["ok"] is True
    data = envelope["data"]
    priv_path = Path(data["private_key_path"])
    pub_path = Path(data["public_key_path"])

    assert priv_path.exists()
    assert pub_path.exists()
    assert stat.S_IMODE(priv_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(pub_path.stat().st_mode) == 0o644
    assert stat.S_IMODE(priv_path.parent.stat().st_mode) == 0o700

    loaded_priv = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    assert isinstance(loaded_priv, rsa.RSAPrivateKey)
    assert loaded_priv.key_size == 1024

    pub_from_pem = load_rsa_public_key(data["public_key_pem"])
    pub_from_b64 = load_rsa_public_key(data["public_key_base64"])
    assert pub_from_pem.public_numbers() == loaded_priv.public_key().public_numbers()
    assert pub_from_b64.public_numbers() == loaded_priv.public_key().public_numbers()
    assert pub_path.read_text(encoding="ascii") == data["public_key_pem"]

    # Second run without --force must exit 2
    dup_res = _run_cli(["--format", "json", "setup", "keygen"])
    assert dup_res.returncode == 2
    dup_err = json.loads(dup_res.stderr)
    assert dup_err["ok"] is False
    assert dup_err["error"]["code"] == "KEYS_ALREADY_EXIST"

    # --force overwrites cleanly
    force_res = _run_cli(["--format", "json", "setup", "keygen", "--force"])
    assert force_res.returncode == 0, force_res.stderr
    force_data = json.loads(force_res.stdout)["data"]
    assert force_data["public_key_base64"] != data["public_key_base64"]


def test_setup_gateway_config_xml_escaping_privacy_and_sync(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    keygen_res = _run_cli(["--format", "json", "setup", "keygen"])
    assert keygen_res.returncode == 0, keygen_res.stderr

    # Default (no mobile supplied): writes placeholder, syncs config.toml
    res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--country-code",
            "HKG",
            "--trade-source",
            "HKG",
            "--env",
            "test",
            "--http-port",
            "12111",
            "--tcp-port",
            "12112",
        ]
    )
    assert res.returncode == 0, res.stderr
    env = json.loads(res.stdout)
    assert env["ok"] is True
    data = env["data"]
    assert data["env"] == "test"
    assert data["domain"] == "https://openapi-daily.hstong.com"
    assert data["private_key_exists"] is True
    assert data["mobile_configured"] is False
    assert data["mobile_placeholder"] is True
    assert data["cli_config_synced"] is True

    gw_xml_path = Path(data["gateway_config_path"])
    assert stat.S_IMODE(gw_xml_path.stat().st_mode) == 0o600
    root = ET.fromstring(gw_xml_path.read_text(encoding="utf-8"))
    assert root.tag == "hs_gateway"
    assert root.findtext("disableSSLVerify") == "0"
    assert root.findtext("domain") == "https://openapi-daily.hstong.com"
    assert root.findtext("mobile") == "YOUR_MOBILE_NUMBER"
    assert root.findtext("countryCode") == "HKG"
    assert root.findtext("tradeSource") == "HKG"
    assert root.findtext("listenHttpPort") == "12111"
    assert root.findtext("listenTcpPort") == "12112"

    # Refuses overwrite without --force
    no_force = _run_cli(["--format", "json", "setup", "gateway-config"])
    assert no_force.returncode == 2
    assert json.loads(no_force.stderr)["error"]["code"] == "FILE_EXISTS"

    # --mobile-stdin must write escaped value to XML and NEVER echo mobile to stdout/stderr
    secret_mobile = "138&0013<8000"
    stdin_out = tmp_path / "custom-gateway.xml"
    stdin_res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--output",
            str(stdin_out),
            "--mobile-stdin",
            "--no-sync-cli-config",
        ],
        stdin_text=f"{secret_mobile}\n",
    )
    assert stdin_res.returncode == 0, stdin_res.stderr
    assert secret_mobile not in stdin_res.stdout
    assert secret_mobile not in stdin_res.stderr
    stdin_data = json.loads(stdin_res.stdout)["data"]
    assert stdin_data["mobile_configured"] is True
    assert stdin_data["mobile_placeholder"] is False
    assert stdin_data["cli_config_synced"] is False
    parsed_custom = ET.fromstring(stdin_out.read_text(encoding="utf-8"))
    assert parsed_custom.findtext("mobile") == secret_mobile
    assert parsed_custom.findtext("domain") == "https://openapi.hstong.com"


def _make_tar_gz(archive_path: Path, entries: list[tuple[str, bytes, int]]) -> Path:
    with tarfile.open(archive_path, "w:gz") as tf:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))
    return archive_path


def test_setup_gateway_install_archive_idempotent_and_doctor(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    closed_http = _get_unused_port()
    closed_tcp = _get_unused_port()

    # Create gateway-config.xml first (with placeholder mobile)
    cfg_res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--country-code",
            "CHN",
            "--trade-source",
            "HKG",
            "--http-port",
            str(closed_http),
            "--tcp-port",
            str(closed_tcp),
        ]
    )
    assert cfg_res.returncode == 0, cfg_res.stderr
    gw_cfg_path = Path(json.loads(cfg_res.stdout)["data"]["gateway_config_path"])

    # Before install, doctor reports gateway_installed = False
    doc_before = _run_cli(["--format", "json", "doctor"])
    assert doc_before.returncode == 0, doc_before.stderr
    doc_before_data = json.loads(doc_before.stdout)["data"]
    assert doc_before_data["stage"] == "need_gateway_start"
    assert doc_before_data["checks"]["gateway_installed"] is False
    assert "gateway-install" in doc_before_data["next_step"]["command"]

    archive_path = _make_tar_gz(
        tmp_path / "gw.tar.gz",
        [("HSOpenAPIGateway", b"#!/bin/sh\necho fake gateway\n", 0o755)],
    )

    install_res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-install",
            "--archive",
            str(archive_path),
        ]
    )
    assert install_res.returncode == 0, install_res.stderr
    inst_env = json.loads(install_res.stdout)
    assert inst_env["ok"] is True
    inst_data = inst_env["data"]
    assert inst_data["already_installed"] is False
    assert inst_data["config_linked"] is True
    assert inst_data["mobile_placeholder"] is True

    binary_path = Path(inst_data["binary_path"])
    assert binary_path.is_file()
    assert os.access(binary_path, os.X_OK)

    config_xml = Path(inst_data["config_xml_path"])
    assert config_xml.is_symlink()
    assert config_xml.resolve() == gw_cfg_path.resolve()

    # Re-running without --force reports already_installed = True
    again_res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-install",
            "--archive",
            str(archive_path),
        ]
    )
    assert again_res.returncode == 0, again_res.stderr
    again_data = json.loads(again_res.stdout)["data"]
    assert again_data["already_installed"] is True
    assert again_data["config_linked"] is True

    # After install, doctor reports gateway_installed = True
    doc_after = _run_cli(["--format", "json", "doctor"])
    assert doc_after.returncode == 0, doc_after.stderr
    doc_after_data = json.loads(doc_after.stdout)["data"]
    assert doc_after_data["stage"] == "need_gateway_start"
    assert doc_after_data["checks"]["gateway_installed"] is True
    assert doc_after_data["checks"]["gateway_binary_path"] == str(binary_path)
    assert "gateway-start" in doc_after_data["next_step"]["command"]


def test_setup_gateway_install_rejects_unsafe_archive(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    evil_archive = _make_tar_gz(
        tmp_path / "evil.tar.gz",
        [("../evil", b"boom", 0o644)],
    )
    res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-install",
            "--archive",
            str(evil_archive),
        ]
    )
    assert res.returncode != 0
    err = json.loads(res.stderr)
    assert err["ok"] is False
    assert err["error"]["code"] == "UNSAFE_ARCHIVE"


def test_setup_gateway_config_mobile_prompt_and_preserve_on_force(
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    mobile_num = "13800000000"
    res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--country-code",
            "CHN",
            "--trade-source",
            "HKG",
            "--mobile-prompt",
        ],
        stdin_text=f"{mobile_num}\n",
    )
    assert res.returncode == 0, res.stderr
    assert mobile_num not in res.stdout
    assert mobile_num not in res.stderr
    data = json.loads(res.stdout)["data"]
    assert data["mobile_configured"] is True
    assert data["mobile_placeholder"] is False

    xml_path = Path(data["gateway_config_path"])
    parsed = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert parsed.findtext("mobile") == mobile_num

    # Re-running with --force without any mobile flag preserves the existing real mobile
    force_res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--force",
            "--country-code",
            "HKG",
            "--trade-source",
            "HKG",
        ]
    )
    assert force_res.returncode == 0, force_res.stderr
    assert mobile_num not in force_res.stdout
    assert mobile_num not in force_res.stderr
    force_data = json.loads(force_res.stdout)["data"]
    assert force_data["mobile_configured"] is True
    assert force_data["mobile_placeholder"] is False
    parsed_after = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert parsed_after.findtext("mobile") == mobile_num
    assert parsed_after.findtext("countryCode") == "HKG"


def test_setup_gateway_start_refuses_placeholder_mobile(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    marker_file = tmp_path / "should_not_exist"
    fake_script = f"#!/bin/sh\ntouch '{marker_file}'\n".encode()
    archive_path = _make_tar_gz(
        tmp_path / "gw.tar.gz",
        [("HSOpenAPIGateway", fake_script, 0o755)],
    )

    cfg_res = _run_cli(["--format", "json", "setup", "gateway-config", "--trade-source", "HKG"])
    assert cfg_res.returncode == 0, cfg_res.stderr

    inst_res = _run_cli(
        ["--format", "json", "setup", "gateway-install", "--archive", str(archive_path)]
    )
    assert inst_res.returncode == 0, inst_res.stderr

    start_res = _run_cli(["--format", "json", "setup", "gateway-start"])
    assert start_res.returncode == 2
    assert not marker_file.exists()
    err = json.loads(start_res.stderr)
    assert err["ok"] is False
    assert err["error"]["code"] == "MOBILE_NOT_CONFIGURED"
    assert "--mobile-prompt" in err["error"]["hint"]


def test_doctor_and_transport_classify_chinese_trade_login_error(
    mock_gateway: MockGateway,
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    msg = "交易相关接口都必须交易登录成功后才可以调用"
    mapped = map_upstream_error(msg, route=Routes.TRADE_QUERY_MARGIN_FUND_INFO)
    assert isinstance(mapped, AuthError)
    assert mapped.subtype == "not_logged_in"
    assert mapped.exit_code == 3

    mock_gateway.enqueue_response(
        Routes.TRADE_QUERY_MARGIN_FUND_INFO,
        ok=False,
        err=msg,
    )
    res = _run_cli(
        [
            "--format",
            "json",
            "--host",
            mock_gateway.host,
            "--port",
            str(mock_gateway.http_port),
            "--tcp-port",
            str(mock_gateway.tcp_port),
            "doctor",
        ]
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)["data"]
    assert data["stage"] == "need_trade_login"
    assert data["checks"]["logged_in"] is False
    assert data["checks"]["auth_reason"] == "not_logged_in"
