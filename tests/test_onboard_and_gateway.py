"""Offline tests for `setup bootstrap`, `onboard`, `gateway` lifecycle, and IP detection."""

from __future__ import annotations

import io
import json
import socket
import stat
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx
import pytest

from huasheng.cli.gateway_cmd import sanitize_log_line
from huasheng.cli.setup_cmd import detect_public_ip
from tests.conftest import build_clean_env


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


def _make_tar_gz(archive_path: Path, entries: list[tuple[str, bytes, int]]) -> Path:
    with tarfile.open(archive_path, "w:gz") as tf:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))
    return archive_path


def test_gateway_config_defaults_hkg_and_preserves_password_cache(
    isolated_huasheng_dirs: dict[str, Path],
) -> None:
    res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--mobile",
            "13800000001",
        ]
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)["data"]
    assert data["trade_source"] == "HKG"
    assert data["remember_password"] is True
    assert data["password_cached"] is False

    xml_path = Path(data["gateway_config_path"])
    root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert root.findtext("tradeSource") == "HKG"
    assert root.findtext("rememberPassword") == "1"

    # Simulate HSOpenAPIGateway writing a password cache token into XML
    cache_elem = root.find("rememberPasswordCache")
    assert cache_elem is not None
    cache_elem.text = "SYNTHETIC_CACHED_TOKEN_ABC"
    xml_path.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")

    # --force with remember-password enabled preserves BOTH mobile and cache (and never echoes them)
    res_keep = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--force",
            "--country-code",
            "HKG",
        ]
    )
    assert res_keep.returncode == 0, res_keep.stderr
    assert "SYNTHETIC_CACHED_TOKEN_ABC" not in res_keep.stdout
    assert "13800000001" not in res_keep.stdout
    keep_data = json.loads(res_keep.stdout)["data"]
    assert keep_data["password_cached"] is True
    assert keep_data["mobile_configured"] is True

    root_keep = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert root_keep.findtext("rememberPasswordCache") == "SYNTHETIC_CACHED_TOKEN_ABC"
    assert root_keep.findtext("mobile") == "13800000001"

    # --no-remember-password clears cache
    res_clear = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--force",
            "--no-remember-password",
        ]
    )
    assert res_clear.returncode == 0, res_clear.stderr
    clear_data = json.loads(res_clear.stdout)["data"]
    assert clear_data["remember_password"] is False
    assert clear_data["password_cached"] is False
    root_clear = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert root_clear.findtext("rememberPassword") == ""
    assert root_clear.findtext("rememberPasswordCache") == ""


def test_setup_bootstrap_and_onboard_non_interactive_idempotent(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    closed_http = _get_unused_port()
    closed_tcp = _get_unused_port()
    archive = _make_tar_gz(
        tmp_path / "gw.tar.gz",
        [("HSOpenAPIGateway", b"#!/bin/sh\necho fake\n", 0o755)],
    )

    res1 = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "bootstrap",
            "--http-port",
            str(closed_http),
            "--tcp-port",
            str(closed_tcp),
            "--archive",
            str(archive),
        ]
    )
    assert res1.returncode == 0, res1.stderr
    env1: dict[str, Any] = json.loads(res1.stdout)
    assert env1["ok"] is True
    d1 = env1["data"]
    assert d1["stage"] == "need_gateway_start"
    assert d1["keys"]["created"] is True
    assert "BEGIN PUBLIC KEY" in d1["keys"]["public_key_pem"]
    assert "BEGIN PRIVATE KEY" not in res1.stdout
    assert d1["config"]["trade_source"] == "HKG"
    assert d1["config"]["remember_password"] is True
    assert d1["gateway"]["installed"] is True
    assert d1["gateway"]["already_installed"] is False
    assert d1["gateway"]["config_linked"] is True
    assert len(d1["human_actions"]) >= 2

    # Second run is idempotent: reuses keys and skips gateway download
    res2 = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "bootstrap",
            "--archive",
            str(archive),
        ]
    )
    assert res2.returncode == 0, res2.stderr
    d2 = json.loads(res2.stdout)["data"]
    assert d2["keys"]["created"] is False
    assert d2["keys"]["public_key_base64"] == d1["keys"]["public_key_base64"]
    assert d2["gateway"]["already_installed"] is True

    # `huasheng onboard --non-interactive` delegates cleanly to bootstrap JSON envelope
    res3 = _run_cli(
        [
            "--format",
            "json",
            "onboard",
            "--non-interactive",
            "--archive",
            str(archive),
        ]
    )
    assert res3.returncode == 0, res3.stderr
    env3 = json.loads(res3.stdout)
    assert env3["ok"] is True
    assert env3["meta"]["command"] == "onboard"
    assert env3["data"]["gateway"]["installed"] is True


def test_gateway_status_logs_sanitization_and_service_install(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    closed_http = _get_unused_port()
    closed_tcp = _get_unused_port()
    archive = _make_tar_gz(
        tmp_path / "gw.tar.gz",
        [("HSOpenAPIGateway", b"#!/bin/sh\necho fake\n", 0o755)],
    )
    boot = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "bootstrap",
            "--http-port",
            str(closed_http),
            "--tcp-port",
            str(closed_tcp),
            "--archive",
            str(archive),
        ]
    )
    assert boot.returncode == 0, boot.stderr
    gw_dir = Path(json.loads(boot.stdout)["data"]["gateway"]["install_dir"])

    # Create synthetic glog file with sensitive tokens to verify redaction
    log_dir = gw_dir / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    info_log = log_dir / "HSOpenAPIGateway.test.log.INFO.20261216.log"
    info_log.write_text(
        "I1216 11:00:00 started gateway\n"
        "I1216 11:00:01 login mobile=13800009999 password=SuperSecret123\n"
        "I1216 11:00:02 <rememberPasswordCache>TOK999</rememberPasswordCache>\n",
        encoding="utf-8",
    )
    (log_dir / "UNKNOWN.INFO").symlink_to(info_log.name)

    logs_res = _run_cli(["--format", "json", "gateway", "logs", "-n", "10"])
    assert logs_res.returncode == 0, logs_res.stderr
    assert "13800009999" not in logs_res.stdout
    assert "SuperSecret123" not in logs_res.stdout
    assert "TOK999" not in logs_res.stdout
    logs_data = json.loads(logs_res.stdout)["data"]
    assert logs_data["line_count"] == 3
    assert any("mobile=***" in line for line in logs_data["lines"])
    assert any("password=***" in line for line in logs_data["lines"])
    assert any(
        "<rememberPasswordCache>***</rememberPasswordCache>" in line
        for line in logs_data["lines"]
    )

    # Direct sanitizer check
    assert sanitize_log_line('{"tradePin": "654321"}') == '{"tradePin": ***}'

    # service-install --dry-run and isolated write
    systemd_dir = tmp_path / "systemd-user"
    env = build_clean_env({"HUASHENG_SYSTEMD_USER_DIR": str(systemd_dir)})
    dry = _run_cli(["--format", "json", "gateway", "service-install", "--dry-run"], env=env)
    assert dry.returncode == 0, dry.stderr
    dry_data = json.loads(dry.stdout)["data"]
    assert dry_data["written"] is False
    assert "ExecStart=" in dry_data["content"]
    assert not systemd_dir.exists()

    write_res = _run_cli(
        ["--format", "json", "gateway", "service-install", "--no-enable"],
        env=env,
    )
    assert write_res.returncode == 0, write_res.stderr
    unit_file = Path(json.loads(write_res.stdout)["data"]["unit_path"])
    assert unit_file.is_file()
    assert stat.S_IMODE(unit_file.stat().st_mode) == 0o644

    # gateway status reports installed & systemd unit present
    status_res = _run_cli(["--format", "json", "gateway", "status"], env=env)
    assert status_res.returncode == 0, status_res.stderr
    st = json.loads(status_res.stdout)["data"]
    assert st["installed"] is True
    assert st["systemd_installed"] is True
    assert st["http_reachable"] is False


def test_gateway_background_nohup_start_stop_and_cache_guard(
    isolated_huasheng_dirs: dict[str, Path],
    tmp_path: Path,
) -> None:
    http_port = _get_unused_port()
    tcp_port = _get_unused_port()

    # Fake HSOpenAPIGateway binary: tiny Python HTTP listener on our ephemeral port
    fake_script = (
        f"#!{sys.executable}\n"
        "import http.server, signal, sys\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_GET(self): self.send_response(200); self.end_headers()\n"
        f"http.server.HTTPServer(('127.0.0.1', {http_port}), H).serve_forever()\n"
    ).encode()
    archive = _make_tar_gz(tmp_path / "fake-gw.tar.gz", [("HSOpenAPIGateway", fake_script, 0o755)])

    # Configure real mobile (but NO password cache yet)
    cfg_res = _run_cli(
        [
            "--format",
            "json",
            "setup",
            "gateway-config",
            "--mobile",
            "13800000002",
            "--http-port",
            str(http_port),
            "--tcp-port",
            str(tcp_port),
        ]
    )
    assert cfg_res.returncode == 0, cfg_res.stderr
    gw_xml = Path(json.loads(cfg_res.stdout)["data"]["gateway_config_path"])

    inst_res = _run_cli(
        ["--format", "json", "setup", "gateway-install", "--archive", str(archive)]
    )
    assert inst_res.returncode == 0, inst_res.stderr

    # Without password cache and without --force, background nohup must refuse
    refused = _run_cli(
        ["--format", "json", "gateway", "start", "-d", "--backend", "nohup"]
    )
    assert refused.returncode == 2
    assert json.loads(refused.stderr)["error"]["code"] == "PASSWORD_CACHE_MISSING"

    # Inject synthetic password cache so background nohup is allowed
    root = ET.fromstring(gw_xml.read_text(encoding="utf-8"))
    cache_elem = root.find("rememberPasswordCache")
    assert cache_elem is not None
    cache_elem.text = "CACHED_OK"
    gw_xml.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")

    try:
        start_res = _run_cli(
            [
                "--format",
                "json",
                "gateway",
                "start",
                "-d",
                "--backend",
                "nohup",
                "--wait",
                "5",
            ]
        )
        assert start_res.returncode == 0, start_res.stderr
        start_data = json.loads(start_res.stdout)["data"]
        assert start_data["started"] is True
        assert start_data["backend"] == "nohup"
        assert start_data["http_reachable"] is True
        assert isinstance(start_data["pid"], int)

        st_res = _run_cli(["--format", "json", "gateway", "status"])
        assert st_res.returncode == 0, st_res.stderr
        st_data = json.loads(st_res.stdout)["data"]
        assert st_data["pid_alive"] is True
        assert st_data["http_reachable"] is True
    finally:
        stop_res = _run_cli(["--format", "json", "gateway", "stop"])
        assert stop_res.returncode == 0, stop_res.stderr
        stop_data = json.loads(stop_res.stdout)["data"]
        assert stop_data["stopped"] is True
        assert stop_data["method"] == "pid"
        assert stop_data["http_reachable"] is False


def test_detect_public_ip_env_disable_and_mocked_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HUASHENG_NO_IP_DETECT", "1")
    assert detect_public_ip() is None

    monkeypatch.delenv("HUASHENG_NO_IP_DETECT", raising=False)

    class _FakeResp:
        def __init__(self, text: str) -> None:
            self.text = text

        def raise_for_status(self) -> None:
            return None

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> _FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def get(self, url: str) -> _FakeResp:
            return _FakeResp("203.0.113.42\n")

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    assert detect_public_ip() == "203.0.113.42"
