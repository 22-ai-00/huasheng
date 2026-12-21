"""Managed HSOpenAPIGateway lifecycle commands (`huasheng gateway ...`)."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import typer

from huasheng.cli.diagnostics import probe_gateway_channels, read_tail_lines
from huasheng.cli.output import CliContext, emit_error, get_cli_context, run_cli_action
from huasheng.cli.setup_cmd import (
    GATEWAY_BINARY_NAME,
    GATEWAY_PACKAGES,
    _build_mobile_prompt_cmd,
    _gateway_binary_name,
    _gateway_dir,
    _has_mobile_placeholder,
    _normalize_platform,
    _read_gateway_xml_fields,
)
from huasheng.config import resolve_config_path, resolve_state_dir
from huasheng.constants import ExchangeType, Routes
from huasheng.errors import AuthError, GatewayError, HuashengError, UpstreamError, ValidationError
from huasheng.pin_store import has_saved_trade_pin, resolve_runtime_trade_pin

DEFAULT_TMUX_SESSION = "huasheng-gateway"
SYSTEMD_UNIT_NAME = "huasheng-gateway.service"

_SENSITIVE_KV_RE = re.compile(
    r"(?i)\b(password|passwd|trade_?pin|rememberPasswordCache|private_?key|mobile"
    r"|token|encryptedKey|deviceNo|sid|sign)\b"
    r"([\"']?\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)
_SENSITIVE_XML_RE = re.compile(
    r"(?i)(<(?:mobile|rememberPasswordCache|password|tradePin)>)"
    r"([^<]*)"
    r"(</(?:mobile|rememberPasswordCache|password|tradePin)>)"
)

gateway_app = typer.Typer(
    name="gateway",
    help="Manage local HSOpenAPIGateway lifecycle (start, stop, status, logs, service-install).",
    no_args_is_help=True,
)


def _gateway_pid_path() -> Path:
    return resolve_state_dir() / "gateway.pid"


def _systemd_unit_path() -> Path:
    override = os.environ.get("HUASHENG_SYSTEMD_USER_DIR", "").strip()
    if override:
        return Path(override).expanduser() / SYSTEMD_UNIT_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "systemd" / "user" / SYSTEMD_UNIT_NAME


def sanitize_log_line(line: str) -> str:
    """Redact common credential/secret patterns from gateway log lines."""
    masked = _SENSITIVE_XML_RE.sub(r"\1***\3", line)
    masked = _SENSITIVE_KV_RE.sub(r"\1\2***", masked)
    return masked


def _read_pid_file() -> int | None:
    pid_path = _gateway_pid_path()
    if not pid_path.is_file():
        return None
    try:
        return int(pid_path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _write_pid_file(pid: int) -> Path:
    pid_path = _gateway_pid_path()
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(pid_path.parent, 0o700)
    pid_path.write_text(f"{pid}\n", encoding="ascii")
    os.chmod(pid_path, 0o600)
    return pid_path


def _is_pid_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _is_tmux_session_running(session_name: str) -> bool:
    if not shutil.which("tmux"):
        return False
    try:
        res = subprocess.run(
            ["tmux", "has-session", "-t", session_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _systemctl_available() -> bool:
    if sys.platform != "linux" or not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "show-environment"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _is_systemd_active() -> bool:
    if sys.platform != "linux" or not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", SYSTEMD_UNIT_NAME],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _preflight_gateway_paths(
    cli_ctx: CliContext,
    install_dir: Path | None,
) -> tuple[str, Path, Path, Path, dict[str, str]]:
    cfg_path = resolve_config_path(cli_ctx.config_file)
    plat = _normalize_platform(sys.platform)
    if plat == "darwin":
        raise ValidationError(
            "macOS uses the HSOpenAPIGateway GUI app (.dmg); launch it from Applications",
            code="MANUAL_START_REQUIRED",
            hint=(
                "Run `huasheng setup gateway-install` to download the .dmg, open it, "
                "and start HSOpenAPIGateway GUI."
            ),
        )
    target_dir = install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
    binary_path = target_dir / _gateway_binary_name(plat)
    config_xml = target_dir / "config.xml"

    if not binary_path.is_file():
        raise ValidationError(
            f"HSOpenAPIGateway binary not found: {binary_path}",
            code="GATEWAY_NOT_INSTALLED",
            hint="Run `huasheng setup gateway-install` first.",
            details={"binary_path": str(binary_path)},
        )
    if not config_xml.exists():
        raise ValidationError(
            f"Gateway config.xml not found: {config_xml}",
            code="GATEWAY_CONFIG_MISSING",
            hint="Run `huasheng setup gateway-config` and `huasheng setup gateway-install`.",
            details={"config_xml_path": str(config_xml)},
        )
    xml_fields = _read_gateway_xml_fields(config_xml)
    if _has_mobile_placeholder(config_xml):
        prompt_cmd = _build_mobile_prompt_cmd(xml_fields)
        raise ValidationError(
            "Gateway config.xml still contains placeholder mobile number (YOUR_MOBILE_NUMBER)",
            code="MOBILE_NOT_CONFIGURED",
            hint=f"Run `{prompt_cmd}` in your terminal first.",
            details={"config_xml_path": str(config_xml)},
        )
    return plat, target_dir, binary_path, config_xml, xml_fields


def start_gateway_background(
    cli_ctx: CliContext,
    *,
    install_dir: Path | None = None,
    backend: str = "auto",
    session_name: str = DEFAULT_TMUX_SESSION,
    wait: float = 10.0,
    force: bool = False,
) -> tuple[dict[str, Any], str]:
    """Launch HSOpenAPIGateway in the background via systemd, tmux, or nohup."""
    plat, target_dir, binary_path, _config_xml, xml_fields = _preflight_gateway_paths(
        cli_ctx, install_dir
    )

    backend_clean = backend.strip().lower()
    if backend_clean not in ("auto", "tmux", "systemd", "nohup"):
        raise ValidationError(
            f"Invalid --backend '{backend}' (expected auto, tmux, systemd, or nohup)",
            code="INVALID_BACKEND",
        )

    with cli_ctx.create_client() as client:
        env_name = client.config.env
        initial_health = client.health_check()
        if initial_health["http_reachable"]:
            trade_logged_in = False
            try:
                client.transport.post(
                    Routes.TRADE_QUERY_MARGIN_FUND_INFO,
                    {"exchangeType": ExchangeType.K.value},
                    allow_auto_login=False,
                )
                trade_logged_in = True
            except (AuthError, GatewayError, UpstreamError):
                if client.config.auto_trade_login:
                    pin, _src = resolve_runtime_trade_pin(client.config)
                    if pin:
                        with contextlib.suppress(HuashengError):
                            trade_logged_in = client.session.trade_login(pin).success
            return (
                {
                    "started": False,
                    "already_running": True,
                    "backend": None,
                    "session_name": None,
                    "pid": _read_pid_file(),
                    "http_reachable": True,
                    "tcp_reachable": initial_health["tcp_reachable"],
                    "trade_logged_in": trade_logged_in,
                    "attach_command": None,
                    "next_step": (
                        "Gateway and TradeLogin are ready."
                        if trade_logged_in
                        else "Run `huasheng auth login` if TradeLogin is not active yet."
                    ),
                },
                env_name,
            )

    password_cached = bool(xml_fields.get("rememberPasswordCache"))

    if backend_clean == "auto":
        if (
            plat == "linux"
            and _systemd_unit_path().is_file()
            and _systemctl_available()
            and password_cached
        ):
            resolved_backend = "systemd"
        elif plat != "win32" and shutil.which("tmux"):
            resolved_backend = "tmux"
        else:
            resolved_backend = "nohup"
    else:
        resolved_backend = backend_clean

    if resolved_backend in ("systemd", "nohup") and not password_cached and not force:
        raise ValidationError(
            "Gateway password cache is empty; first-time login/SMS binding requires interactive "
            "terminal input",
            code="PASSWORD_CACHE_MISSING",
            hint=(
                "Run `huasheng onboard` or `huasheng gateway start` interactively once to "
                "complete SMS device binding, or use `--backend tmux` and attach via "
                f"`tmux attach -t {session_name}`."
            ),
        )

    launched_pid: int | None = None
    attach_command: str | None = None

    if resolved_backend == "tmux":
        if not shutil.which("tmux"):
            raise ValidationError(
                "tmux is not installed on PATH",
                code="TMUX_NOT_INSTALLED",
                hint=(
                    "Install tmux or pass `--backend nohup` / run foreground "
                    "`huasheng gateway start`."
                ),
            )
        if _is_tmux_session_running(session_name):
            if force:
                subprocess.run(
                    ["tmux", "kill-session", "-t", session_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
            else:
                with cli_ctx.create_client() as client:
                    h = client.health_check()
                return (
                    {
                        "started": False,
                        "already_running": True,
                        "backend": "tmux",
                        "session_name": session_name,
                        "pid": None,
                        "http_reachable": h["http_reachable"],
                        "tcp_reachable": h["tcp_reachable"],
                        "attach_command": f"tmux attach -t {session_name}",
                        "next_step": (
                            f"Attach with `tmux attach -t {session_name}` or check status."
                        ),
                    },
                    env_name,
                )
        res = subprocess.run(
            [
                "tmux",
                "new-session",
                "-d",
                "-s",
                session_name,
                "-c",
                str(target_dir),
                str(binary_path),
            ],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if res.returncode != 0:
            raise GatewayError(
                f"Failed to start tmux session '{session_name}': {res.stderr.strip()}",
                code="GATEWAY_START_FAILED",
            )
        attach_command = f"tmux attach -t {session_name}"
    elif resolved_backend == "systemd":
        unit_path = _systemd_unit_path()
        if not unit_path.is_file():
            raise ValidationError(
                f"systemd user unit not found: {unit_path}",
                code="SERVICE_NOT_INSTALLED",
                hint="Run `huasheng gateway service-install` first.",
            )
        res = subprocess.run(
            ["systemctl", "--user", "start", SYSTEMD_UNIT_NAME],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if res.returncode != 0:
            raise GatewayError(
                f"Failed to start {SYSTEMD_UNIT_NAME}: {res.stderr.strip()}",
                code="GATEWAY_START_FAILED",
            )
    else:
        log_path = target_dir / "gateway-console.log"
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            with os.fdopen(fd, "ab") as log_fh:
                proc = subprocess.Popen(
                    [str(binary_path)],
                    cwd=str(target_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except OSError as exc:
            raise GatewayError(
                f"Failed to launch HSOpenAPIGateway: {exc}",
                code="GATEWAY_START_FAILED",
            ) from exc
        launched_pid = proc.pid
        _write_pid_file(proc.pid)

    poll_budget = (
        min(max(wait, 0.0), 2.0)
        if (resolved_backend == "tmux" and not password_cached)
        else max(wait, 0.0)
    )
    deadline = time.monotonic() + poll_budget
    health = {"http_reachable": False, "tcp_reachable": False}
    trade_logged_in = False
    with cli_ctx.create_client() as client:
        while True:
            health = client.health_check()
            if health["http_reachable"] or time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        if health["http_reachable"] and client.config.auto_trade_login:
            pin, _src = resolve_runtime_trade_pin(client.config)
            if pin:
                with contextlib.suppress(HuashengError):
                    trade_logged_in = client.session.trade_login(pin).success

    if health["http_reachable"] and trade_logged_in:
        next_step = "Gateway is reachable and TradeLogin succeeded automatically."
    elif health["http_reachable"]:
        next_step = "Gateway is reachable. Run `huasheng auth login` in your terminal."
    elif attach_command:
        next_step = (
            f"Run `{attach_command}` to complete login/SMS device binding, press Ctrl-b then d to "
            "detach, then run `huasheng auth login`."
        )
    else:
        next_step = (
            "Gateway is starting. Check `huasheng gateway status` or `huasheng gateway logs`."
        )

    return (
        {
            "started": True,
            "already_running": False,
            "backend": resolved_backend,
            "session_name": session_name if resolved_backend == "tmux" else None,
            "pid": launched_pid,
            "http_reachable": health["http_reachable"],
            "tcp_reachable": health["tcp_reachable"],
            "trade_logged_in": trade_logged_in,
            "attach_command": attach_command,
            "next_step": next_step,
        },
        env_name,
    )


@gateway_app.command("start")
def gateway_start(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Directory where HSOpenAPIGateway is installed.",
    ),
    background: bool = typer.Option(
        False,
        "--background",
        "-d",
        help="Run HSOpenAPIGateway in the background via systemd, tmux, or nohup.",
    ),
    backend: str = typer.Option(
        "auto",
        "--backend",
        help="Background backend: auto, tmux, systemd, or nohup.",
    ),
    session_name: str = typer.Option(
        DEFAULT_TMUX_SESSION,
        "--session-name",
        help="tmux session name when using `--backend tmux`.",
    ),
    wait: float = typer.Option(
        10.0,
        "--wait",
        help="Seconds to wait for Gateway HTTP port after background launch.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Allow background start even without cached login password (or restart tmux session).",
    ),
) -> None:
    """Start HSOpenAPIGateway in the foreground (interactive) or background (`-d`)."""
    if background:

        def _run_bg(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            payload, env_name = start_gateway_background(
                cli_ctx,
                install_dir=install_dir,
                backend=backend,
                session_name=session_name,
                wait=wait,
                force=force,
            )
            return payload, env_name, False, 1

        run_cli_action(ctx, "gateway start", _run_bg)
        return

    cli_ctx = get_cli_context(ctx)
    try:
        plat, target_dir, binary_path, _config_xml, _xml_fields = _preflight_gateway_paths(
            cli_ctx, install_dir
        )
    except HuashengError as exc:
        emit_error(cli_ctx, exc, command="gateway start")
        return

    os.chdir(target_dir)
    if plat == "win32":
        rc = subprocess.call([str(binary_path)])
        raise typer.Exit(code=rc)
    os.execv(str(binary_path), [str(binary_path)])


@gateway_app.command("status")
def gateway_status(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Directory where HSOpenAPIGateway is installed.",
    ),
    session_name: str = typer.Option(
        DEFAULT_TMUX_SESSION,
        "--session-name",
        help="tmux session name to inspect.",
    ),
) -> None:
    """Inspect HSOpenAPIGateway installation, daemon state, reachability, and TradeLogin."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg_path = resolve_config_path(cli_ctx.config_file)
        target_dir = install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
        bin_name = (
            GATEWAY_PACKAGES["darwin"]["local_name"]
            if sys.platform == "darwin"
            else GATEWAY_BINARY_NAME
        )
        binary_path = target_dir / bin_name
        config_xml = target_dir / "config.xml"
        config_exists = config_xml.exists()
        xml_fields = _read_gateway_xml_fields(config_xml) if config_exists else {}
        mobile_configured = config_exists and not _has_mobile_placeholder(config_xml)
        remember_password = xml_fields.get("rememberPassword") == "1"
        password_cached = bool(xml_fields.get("rememberPasswordCache"))

        pid = _read_pid_file()
        pid_alive = _is_pid_alive(pid)
        tmux_running = _is_tmux_session_running(session_name)
        unit_path = _systemd_unit_path()
        systemd_installed = unit_path.is_file()
        systemd_active = _is_systemd_active() if systemd_installed else False

        with cli_ctx.create_client() as client:
            cfg = client.config
            diag = probe_gateway_channels(client, gateway_dir=target_dir)
        health = diag["health"]
        logged_in = bool(diag["logged_in"])
        auth_reason = diag["auth_reason"]
        market_data_ok = bool(diag["market_data_ok"])
        if health["http_reachable"] and logged_in and market_data_ok:
            overall_status = "ready"
        elif health["http_reachable"] and logged_in:
            overall_status = "degraded"
        elif health["http_reachable"]:
            overall_status = "need_trade_login"
        else:
            overall_status = "stopped"

        pin_saved, pin_source = has_saved_trade_pin(state_dir=cfg.state_dir)
        payload: dict[str, Any] = {
            "overall_status": overall_status,
            "install_dir": str(target_dir),
            "binary_path": str(binary_path),
            "installed": binary_path.is_file(),
            "config_xml_path": str(config_xml),
            "config_exists": config_exists,
            "mobile_configured": mobile_configured,
            "remember_password": remember_password,
            "password_cached": password_cached,
            "pin_saved": pin_saved,
            "pin_source": pin_source or ("env" if cfg.trade_pin else None),
            "auto_trade_login": cfg.auto_trade_login,
            "tmux_session": session_name,
            "tmux_running": tmux_running,
            "systemd_unit_path": str(unit_path),
            "systemd_installed": systemd_installed,
            "systemd_active": systemd_active,
            "pid": pid,
            "pid_alive": pid_alive,
            "gateway_host": cfg.host,
            "gateway_http_port": cfg.http_port,
            "gateway_tcp_port": cfg.tcp_port,
            "http_reachable": health["http_reachable"],
            "tcp_reachable": health["tcp_reachable"],
            "logged_in": logged_in,
            "auth_reason": auth_reason,
            "trade_channel_ok": bool(diag["trade_channel_ok"]),
            "market_data_ok": market_data_ok,
            "market_data_pull_ok": bool(diag["market_data_pull_ok"]),
            "market_data_push_ok": diag["market_data_push_ok"],
            "market_data_reason": diag["market_data_reason"],
            "market_data_message": diag["market_data_message"],
            "channels": diag["channels"],
        }
        return payload, cfg.env, False, 1

    run_cli_action(ctx, "gateway status", _run)


@gateway_app.command("stop")
def gateway_stop(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Directory where HSOpenAPIGateway is installed.",
    ),
    session_name: str = typer.Option(
        DEFAULT_TMUX_SESSION,
        "--session-name",
        help="tmux session name to stop if running.",
    ),
) -> None:
    """Gracefully stop a managed background HSOpenAPIGateway instance."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        _ = install_dir
        cfg = cli_ctx.load_config()
        stopped = False
        method: str | None = None
        note: str | None = None

        if _systemd_unit_path().is_file() and _is_systemd_active():
            res = subprocess.run(
                ["systemctl", "--user", "stop", SYSTEMD_UNIT_NAME],
                capture_output=True,
                text=True,
                timeout=10.0,
                check=False,
            )
            if res.returncode == 0:
                stopped = True
                method = "systemd"

        if not stopped and _is_tmux_session_running(session_name):
            subprocess.run(
                ["tmux", "send-keys", "-t", session_name, "q", "Enter"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
            deadline = time.monotonic() + 2.0
            while _is_tmux_session_running(session_name) and time.monotonic() < deadline:
                time.sleep(0.2)
            if _is_tmux_session_running(session_name):
                subprocess.run(
                    ["tmux", "kill-session", "-t", session_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
            stopped = not _is_tmux_session_running(session_name)
            method = "tmux"

        pid_path = _gateway_pid_path()
        pid = _read_pid_file()
        if not stopped and pid is not None:
            if _is_pid_alive(pid):
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)
                deadline = time.monotonic() + 3.0
                while _is_pid_alive(pid) and time.monotonic() < deadline:
                    time.sleep(0.2)
                stopped = not _is_pid_alive(pid)
                method = "pid"
            pid_path.unlink(missing_ok=True)

        with cli_ctx.create_client() as client:
            health = client.health_check()

        if not stopped and health["http_reachable"]:
            note = (
                "Gateway HTTP port is still reachable from an unmanaged foreground/external "
                "process; stop it directly in its own terminal (press q)."
            )

        payload: dict[str, Any] = {
            "stopped": stopped,
            "method": method,
            "http_reachable": health["http_reachable"],
            "tcp_reachable": health["tcp_reachable"],
            "note": note,
        }
        return payload, cfg.env, False, 1

    run_cli_action(ctx, "gateway stop", _run)


def _find_gateway_log_file(target_dir: Path, level: str) -> Path | None:
    log_dir = target_dir / "log"
    if log_dir.is_dir():
        symlink_candidate = log_dir / f"UNKNOWN.{level}"
        if symlink_candidate.is_file():
            return symlink_candidate
        matching = sorted(
            log_dir.glob(f"*log.{level}*.log"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if matching:
            return matching[0]
    console_log = target_dir / "gateway-console.log"
    if console_log.is_file():
        return console_log
    return None


@gateway_app.command("logs")
def gateway_logs(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Directory where HSOpenAPIGateway is installed.",
    ),
    level: str = typer.Option(
        "INFO",
        "--level",
        help="Log level: INFO, WARNING, or ERROR.",
    ),
    lines: int = typer.Option(
        50,
        "--lines",
        "-n",
        help="Number of trailing log lines to return (1-1000).",
    ),
) -> None:
    """Show trailing sanitized lines from HSOpenAPIGateway logs."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        cfg_path = resolve_config_path(cli_ctx.config_file)
        level_clean = level.strip().upper()
        if level_clean not in ("INFO", "WARNING", "ERROR"):
            raise ValidationError(
                f"Invalid --level '{level}' (expected INFO, WARNING, or ERROR)",
                code="INVALID_LOG_LEVEL",
            )
        if not (1 <= lines <= 1000):
            raise ValidationError(
                "--lines must be between 1 and 1000",
                code="INVALID_LINES",
            )

        target_dir = install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
        log_file = _find_gateway_log_file(target_dir, level_clean)
        if log_file is None:
            raise ValidationError(
                f"No {level_clean} log file found under {target_dir}",
                code="LOG_FILE_NOT_FOUND",
                hint="Start HSOpenAPIGateway first to generate logs.",
                details={"install_dir": str(target_dir), "level": level_clean},
            )

        result_lines = [
            sanitize_log_line(raw_line) for raw_line in read_tail_lines(log_file, lines)
        ]
        payload: dict[str, Any] = {
            "log_file": str(log_file.resolve()),
            "level": level_clean,
            "line_count": len(result_lines),
            "lines": result_lines,
        }
        return payload, cfg.env, False, len(result_lines)

    run_cli_action(ctx, "gateway logs", _run)


def _render_systemd_unit(target_dir: Path, binary_path: Path) -> str:
    return (
        "[Unit]\n"
        "Description=Huasheng OpenAPI Gateway (HSOpenAPIGateway)\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "StartLimitIntervalSec=300\n"
        "StartLimitBurst=10\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={target_dir}\n"
        f"ExecStart={binary_path}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "TimeoutStopSec=15\n"
        "KillSignal=SIGTERM\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


@gateway_app.command("service-install")
def gateway_service_install(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Directory where HSOpenAPIGateway is installed.",
    ),
    enable: bool = typer.Option(
        True,
        "--enable/--no-enable",
        help="Enable the user systemd service to start on login.",
    ),
    start: bool = typer.Option(
        False,
        "--start/--no-start",
        help="Also start the user systemd service immediately.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Render the systemd unit file without writing to disk.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite existing systemd unit file.",
    ),
) -> None:
    """Install a user-level systemd service for HSOpenAPIGateway (Linux only, no sudo)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        cfg_path = resolve_config_path(cli_ctx.config_file)
        plat = _normalize_platform(sys.platform)
        if plat != "linux":
            raise ValidationError(
                f"systemd user service installation is only supported on Linux (got '{plat}')",
                code="UNSUPPORTED_PLATFORM",
                hint=(
                    "On macOS use the HSOpenAPIGateway GUI app Login Items; "
                    "on Windows use Task Scheduler."
                ),
            )

        target_dir = install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
        binary_path = target_dir / _gateway_binary_name(plat)
        if not dry_run and not binary_path.is_file():
            raise ValidationError(
                f"HSOpenAPIGateway binary not found: {binary_path}",
                code="GATEWAY_NOT_INSTALLED",
                hint="Run `huasheng setup gateway-install` first.",
            )

        unit_path = _systemd_unit_path()
        unit_content = _render_systemd_unit(target_dir, binary_path)

        if dry_run:
            return (
                {
                    "unit_path": str(unit_path),
                    "written": False,
                    "systemd_reloaded": False,
                    "enabled": False,
                    "started": False,
                    "content": unit_content,
                },
                cfg.env,
                True,
                1,
            )

        if unit_path.exists() and not force:
            raise ValidationError(
                f"systemd unit already exists: {unit_path}",
                code="FILE_EXISTS",
                hint="Pass --force to overwrite the existing unit file.",
            )

        unit_path.parent.mkdir(parents=True, exist_ok=True)
        unit_path.write_text(unit_content, encoding="utf-8")
        os.chmod(unit_path, 0o644)

        reloaded = False
        enabled_ok = False
        started_ok = False
        note: str | None = None

        if _systemctl_available():
            r_reload = subprocess.run(
                ["systemctl", "--user", "daemon-reload"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            reloaded = r_reload.returncode == 0
            if reloaded and enable:
                r_en = subprocess.run(
                    ["systemctl", "--user", "enable", SYSTEMD_UNIT_NAME],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                )
                enabled_ok = r_en.returncode == 0
            if reloaded and start:
                r_st = subprocess.run(
                    ["systemctl", "--user", "start", SYSTEMD_UNIT_NAME],
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=False,
                )
                started_ok = r_st.returncode == 0
        else:
            note = (
                "User systemd bus is not active in this session. Unit file was written; run "
                "`systemctl --user daemon-reload && systemctl --user enable --now "
                f"{SYSTEMD_UNIT_NAME}` in a systemd login session."
            )

        return (
            {
                "unit_path": str(unit_path),
                "written": True,
                "systemd_reloaded": reloaded,
                "enabled": enabled_ok,
                "started": started_ok,
                "note": note,
            },
            cfg.env,
            False,
            1,
        )

    run_cli_action(ctx, "gateway service-install", _run)


__all__ = [
    "DEFAULT_TMUX_SESSION",
    "SYSTEMD_UNIT_NAME",
    "gateway_app",
    "gateway_logs",
    "gateway_service_install",
    "gateway_start",
    "gateway_status",
    "gateway_stop",
    "sanitize_log_line",
    "start_gateway_background",
]
