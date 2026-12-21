"""Onboarding diagnostic and setup CLI commands (`huasheng doctor`, `huasheng setup ...`)."""

from __future__ import annotations

import ipaddress
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import httpx
import typer

from huasheng import __version__
from huasheng.cli.diagnostics import probe_gateway_channels
from huasheng.cli.output import CliContext, emit_error, get_cli_context, run_cli_action
from huasheng.config import HuashengConfig, resolve_config_path
from huasheng.crypto import generate_rsa_1024_pkcs8_keypair
from huasheng.errors import GatewayError, HuashengError, ValidationError
from huasheng.pin_store import has_saved_trade_pin

OFFICIAL_DOCS_URL = "http://quant-open.hstong.com/api-docs/"
OFFICIAL_GUIDELINES_URL = "http://quant-open.hstong.com/api-docs/introduction/guidelines.html"
OFFICIAL_PORTAL_URL = (
    "https://passport.hstong.com/login"
    "?target=https%253A%252F%252Fquant-open.hstong.com%252Fdeveloper%252Fapply"
)
OFFICIAL_GATEWAY_DOWNLOAD_URL = (
    "http://quant-open.hstong.com/api-docs/quick-start/openapi-sdk-download.html"
)
GATEWAY_DOWNLOAD_BASE = "https://r.hstong.com/v2/quant-open/"
GATEWAY_PACKAGES: dict[str, dict[str, str]] = {
    "linux": {
        "filename": (
            "%E5%8D%8E%E7%9B%9B%E9%80%9AOpenAPI-Gateway"
            "%E5%AE%A2%E6%88%B7%E7%AB%AF-Linux%E5%91%BD%E4%BB%A4%E8%A1%8C.tar.gz"
        ),
        "kind": "tar.gz",
        "local_name": "HSOpenAPIGateway-linux.tar.gz",
    },
    "win32": {
        "filename": (
            "%E5%8D%8E%E7%9B%9B%E9%80%9AOpenAPI-Gateway"
            "%E5%AE%A2%E6%88%B7%E7%AB%AF-Windows%E5%91%BD%E4%BB%A4%E8%A1%8C.zip"
        ),
        "kind": "zip",
        "local_name": "HSOpenAPIGateway-windows.zip",
    },
    "darwin": {
        "filename": (
            "%E5%8D%8E%E7%9B%9B%E9%80%9AOpenAPI-Gateway"
            "%E5%AE%A2%E6%88%B7%E7%AB%AF-macOS%E5%AE%89%E8%A3%85%E5%8C%85.dmg"
        ),
        "kind": "dmg",
        "local_name": "HSOpenAPIGateway-macOS.dmg",
    },
}
GATEWAY_BINARY_NAME = "HSOpenAPIGateway.exe" if sys.platform == "win32" else "HSOpenAPIGateway"
MOBILE_PLACEHOLDER = "YOUR_MOBILE_NUMBER"
PROD_GATEWAY_DOMAIN = "https://openapi.hstong.com"
TEST_GATEWAY_DOMAIN = "https://openapi-daily.hstong.com"
PUBLIC_IP_ENDPOINTS: tuple[str, ...] = (
    "https://api.ipify.org",
    "https://ifconfig.me/ip",
)
IP_WHITELIST_HINT = (
    "Add this machine's public egress IPv4 to the Huasheng Developer Portal IP whitelist "
    "(on cloud VMs, assign a static external IP so restarts do not change it)."
)

setup_app = typer.Typer(
    name="setup",
    help="Onboarding helpers for RSA-1024 PKCS#8 keys and HSOpenAPIGateway.",
    no_args_is_help=True,
)


def _normalize_platform(raw_platform: str | None = None) -> str:
    plat = (raw_platform or sys.platform).lower()
    if plat.startswith("linux"):
        return "linux"
    if plat == "win32":
        return "win32"
    if plat == "darwin":
        return "darwin"
    raise ValidationError(
        f"Unsupported platform '{plat}' for automatic HSOpenAPIGateway installation",
        code="UNSUPPORTED_PLATFORM",
        hint=f"Download manually from {OFFICIAL_GATEWAY_DOWNLOAD_URL}",
    )


def _gateway_binary_name(plat: str) -> str:
    return "HSOpenAPIGateway.exe" if plat == "win32" else "HSOpenAPIGateway"


def _gateway_dir(cfg_path: Path) -> Path:
    return cfg_path.parent / "gateway"


def _read_gateway_xml_fields(xml_path: Path) -> dict[str, str]:
    if not xml_path.is_file():
        return {}
    try:
        root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError):
        return {}
    fields: dict[str, str] = {}
    for tag in (
        "mobile",
        "countryCode",
        "tradeSource",
        "domain",
        "rememberPassword",
        "rememberPasswordCache",
        "logLevel",
        "logCleaner",
        "retryConnectTime",
    ):
        text = root.findtext(tag)
        if text is not None:
            fields[tag] = text.strip()
    return fields


def _has_mobile_placeholder(xml_path: Path) -> bool:
    if not xml_path.is_file():
        return False
    fields = _read_gateway_xml_fields(xml_path)
    if fields:
        mobile_val = fields.get("mobile", "")
        return not mobile_val or mobile_val == MOBILE_PLACEHOLDER
    try:
        return MOBILE_PLACEHOLDER in xml_path.read_text(encoding="utf-8")
    except OSError:
        return False


def _build_mobile_prompt_cmd(xml_fields: dict[str, str]) -> str:
    cc = xml_fields.get("countryCode") or "CHN"
    ts = xml_fields.get("tradeSource") or "HKG"
    return (
        f"huasheng setup gateway-config --force "
        f"--country-code {cc} --trade-source {ts} --mobile-prompt"
    )


def detect_public_ip(timeout: float = 2.5) -> str | None:
    """Detect this machine's public egress IPv4 address (returns None if disabled or offline)."""
    if os.environ.get("HUASHENG_NO_IP_DETECT", "").strip().lower() in ("1", "true", "yes"):
        return None
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            for endpoint in PUBLIC_IP_ENDPOINTS:
                try:
                    resp = client.get(endpoint)
                    resp.raise_for_status()
                    candidate = resp.text.strip()
                    ipaddress.IPv4Address(candidate)
                    return candidate
                except (httpx.HTTPError, ValueError, OSError):
                    continue
    except OSError:
        return None
    return None


def _extract_public_key_b64_from_pem(pub_pem_text: str) -> str:
    lines = [
        line.strip()
        for line in pub_pem_text.splitlines()
        if line.strip() and not line.strip().startswith("-----")
    ]
    return "".join(lines)


def ensure_keypair(keys_dir: Path, *, force: bool = False) -> dict[str, Any]:
    """Create RSA-1024 PKCS#8 keypair if absent (or force); NEVER reads private key contents."""
    priv_path = keys_dir / "rsa_private_pkcs8.pem"
    pub_path = keys_dir / "rsa_public.pem"

    if priv_path.is_file() and pub_path.is_file() and not force:
        pub_pem_text = pub_path.read_text(encoding="ascii")
        pub_b64 = _extract_public_key_b64_from_pem(pub_pem_text)
        return {
            "created": False,
            "private_key_path": str(priv_path),
            "public_key_path": str(pub_path),
            "public_key_pem": pub_pem_text,
            "public_key_base64": pub_b64,
            "key_bits": 1024,
            "format": "PKCS#8 (unencrypted)",
        }

    priv_pem, pub_pem, pub_b64 = generate_rsa_1024_pkcs8_keypair()
    _write_secure_file(priv_path, priv_pem, 0o600)
    _write_secure_file(pub_path, pub_pem, 0o644)
    return {
        "created": True,
        "private_key_path": str(priv_path),
        "public_key_path": str(pub_path),
        "public_key_pem": pub_pem.decode("ascii"),
        "public_key_base64": pub_b64,
        "key_bits": 1024,
        "format": "PKCS#8 (unencrypted)",
    }


def _validate_archive_member_path(name: str) -> None:
    if not name:
        return
    posix_parts = PurePosixPath(name).parts
    win_parts = PureWindowsPath(name).parts
    if (
        name.startswith(("/", "\\"))
        or Path(name).is_absolute()
        or ".." in posix_parts
        or ".." in win_parts
        or (len(win_parts) > 0 and ":" in win_parts[0])
    ):
        raise ValidationError(
            f"Archive contains unsafe path: {name}",
            code="UNSAFE_ARCHIVE",
        )


def _extract_tar_gz_safely(archive_path: Path, dest_dir: Path) -> None:
    try:
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise ValidationError(
                        f"Archive contains unsupported link or special file: {member.name}",
                        code="UNSAFE_ARCHIVE",
                    )
                _validate_archive_member_path(member.name)
            if hasattr(tarfile, "data_filter"):
                tf.extractall(dest_dir, filter="data")
            else:
                tf.extractall(dest_dir)
    except ValidationError:
        raise
    except (tarfile.TarError, OSError) as exc:
        raise ValidationError(
            f"Failed to extract tar archive '{archive_path}': {exc}",
            code="INVALID_ARCHIVE",
        ) from exc


def _extract_zip_safely(archive_path: Path, dest_dir: Path) -> None:
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                _validate_archive_member_path(info.filename)
                mode = (info.external_attr >> 16) & 0o170000
                if stat.S_ISLNK(mode):
                    raise ValidationError(
                        f"Archive contains unsupported symlink: {info.filename}",
                        code="UNSAFE_ARCHIVE",
                    )
            zf.extractall(dest_dir)
    except ValidationError:
        raise
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValidationError(
            f"Failed to extract zip archive '{archive_path}': {exc}",
            code="INVALID_ARCHIVE",
        ) from exc


def _infer_archive_kind(archive_path: Path, default_kind: str) -> str:
    lower = archive_path.name.lower()
    if lower.endswith(".zip"):
        return "zip"
    if lower.endswith(".dmg"):
        return "dmg"
    if lower.endswith((".tar.gz", ".tgz", ".tar")):
        return "tar.gz"
    return default_kind


def _link_gateway_config(source_xml: Path, dest_xml: Path, plat: str) -> bool:
    if not source_xml.is_file():
        return False
    if dest_xml.is_dir() and not dest_xml.is_symlink():
        raise ValidationError(
            f"Cannot place config.xml because a directory exists at {dest_xml}",
            code="CONFIG_LINK_FAILED",
        )
    if dest_xml.exists() or dest_xml.is_symlink():
        dest_xml.unlink()
    if plat == "win32":
        shutil.copy2(source_xml, dest_xml)
        os.chmod(dest_xml, 0o600)
    else:
        dest_xml.symlink_to(source_xml)
    return True


def _write_secure_file(path: Path, content: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
    finally:
        os.chmod(path, mode)


def _build_doctor_next_step(stage: str, *, gateway_installed: bool = False) -> dict[str, str]:
    if stage == "ready":
        return {
            "id": "ready",
            "title": "Huasheng OpenAPI Gateway and TradeLogin session are ready",
            "agent_action": (
                "Proceed directly with the user's market query, portfolio, or trading request."
            ),
            "user_action": "None required.",
            "command": "huasheng --format json portfolio --market all",
        }
    if stage == "degraded":
        return {
            "id": "market_data_degraded",
            "title": "Trade channel is ready, but market-data channel is degraded",
            "agent_action": (
                "Trade routes (`positions`, `assets`, `fx`, `order list`) and "
                "`huasheng --format json portfolio --market all` (using pure-Huasheng "
                "`position_fallback`) remain usable. Inspect `huasheng gateway logs "
                "--level WARNING -n 50`; if `10009:login overtime or invalid` persists, "
                "instruct the user to refresh Gateway login interactively via `huasheng onboard`."
            ),
            "user_action": (
                "Run `huasheng gateway logs --level WARNING -n 50` to inspect the quote channel; "
                "if `10009:login overtime or invalid` persists after restart, run "
                "`huasheng onboard` in your local terminal to refresh the login cache."
            ),
            "command": "huasheng gateway logs --level WARNING -n 50",
        }
    if stage == "need_trade_login":
        return {
            "id": "trade_login",
            "title": "Authenticate TradeLogin session on running HSOpenAPIGateway",
            "agent_action": (
                "NEVER ask the user to paste their Trade PIN in chat. Instruct the user to run "
                "`huasheng auth login` in their own terminal (or set HUASHENG_TRADE_PIN in shell), "
                "then re-run `huasheng --format json doctor`."
            ),
            "user_action": (
                "Run `huasheng auth login` in your local terminal and enter your 6-digit Trade PIN."
            ),
            "command": "huasheng auth login",
        }
    if stage == "need_gateway_start":
        if not gateway_installed:
            return {
                "id": "start_gateway",
                "title": "Install and start HSOpenAPIGateway",
                "agent_action": (
                    "Run `huasheng --format json setup gateway-install` to automatically download "
                    "HSOpenAPIGateway and link `config.xml`. Then instruct the user to fill their "
                    "mobile number via `huasheng setup gateway-config --force --mobile-prompt` "
                    "(if placeholder) and run `huasheng setup gateway-start` in their own terminal "
                    "(ideally inside tmux/screen), then re-run `huasheng --format json doctor`."
                ),
                "user_action": (
                    "Install HSOpenAPIGateway via `huasheng setup gateway-install`, configure "
                    "mobile number if needed, then start it with `huasheng setup gateway-start`."
                ),
                "command": "huasheng setup gateway-install",
            }
        return {
            "id": "start_gateway",
            "title": "Start HSOpenAPIGateway or verify Gateway host/port settings",
            "agent_action": (
                "Ask the user to start HSOpenAPIGateway in their own terminal via "
                "`huasheng onboard` or `huasheng gateway start` (or `huasheng gateway start -d` "
                "if device binding is already cached), then re-run `huasheng --format json doctor`."
            ),
            "user_action": (
                "Run `huasheng onboard` or `huasheng gateway start` in your terminal and complete "
                "one-time SMS device binding if prompted."
            ),
            "command": "huasheng setup gateway-start",
        }
    return {
        "id": "gateway_setup",
        "title": "Complete Huasheng OpenAPI onboarding, RSA keys, and Gateway installation",
        "agent_action": (
            "Run `huasheng --format json setup bootstrap --trade-source HKG` to generate RSA keys, "
            "detect this machine's public egress IP, write gateway-config.xml, and install "
            "HSOpenAPIGateway in one step. Then give the user their public key, public IP for the "
            "Developer Portal whitelist, and instruct them to run `huasheng onboard` in their own "
            "terminal to enter mobile, bind device, and run TradeLogin."
        ),
        "user_action": (
            "Run `huasheng onboard` in your local terminal (or let your AI run "
            "`huasheng --format json setup bootstrap` first)."
        ),
        "command": "huasheng --format json setup bootstrap",
    }


_LOG_LEVEL_NAME_MAP: dict[str, str] = {
    "0": "0",
    "1": "1",
    "2": "2",
    "3": "3",
    "INFO": "0",
    "WARNING": "1",
    "WARN": "1",
    "ERROR": "2",
    "FATAL": "3",
}


def _normalize_log_level(raw: str) -> str:
    cleaned = raw.strip().upper()
    if not cleaned:
        return ""
    if cleaned not in _LOG_LEVEL_NAME_MAP:
        raise ValidationError(
            f"Invalid --log-level '{raw}' (expected 0/1/2/3 or INFO/WARNING/ERROR/FATAL)",
            code="INVALID_LOG_LEVEL",
        )
    return _LOG_LEVEL_NAME_MAP[cleaned]


def _render_gateway_xml(
    *,
    domain: str,
    private_key_path: Path,
    mobile: str,
    country_code: str,
    trade_source: str,
    listen_ip: str,
    http_port: int,
    tcp_port: int,
    remember_password: bool = True,
    remember_password_cache: str = "",
    log_level: str = "",
    log_cleaner: str = "",
    retry_connect_time: str = "",
) -> str:
    remember_val = "1" if remember_password else ""
    cache_val = remember_password_cache if remember_password else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- Huasheng OpenAPI Gateway configuration (generated by huasheng CLI) -->\n"
        "<hs_gateway>\n"
        "    <disableSSLVerify>0</disableSSLVerify>\n"
        f"    <domain>{xml_escape(domain)}</domain>\n"
        "    <platPubKeyPath></platPubKeyPath>\n"
        f"    <privateKeyPath>{xml_escape(str(private_key_path))}</privateKeyPath>\n"
        f"    <mobile>{xml_escape(mobile)}</mobile>\n"
        f"    <countryCode>{xml_escape(country_code)}</countryCode>\n"
        f"    <rememberPassword>{remember_val}</rememberPassword>\n"
        f"    <rememberPasswordCache>{xml_escape(cache_val)}</rememberPasswordCache>\n"
        f"    <tradeSource>{xml_escape(trade_source)}</tradeSource>\n"
        f"    <listenIp>{xml_escape(listen_ip)}</listenIp>\n"
        f"    <listenHttpPort>{http_port}</listenHttpPort>\n"
        f"    <listenTcpPort>{tcp_port}</listenTcpPort>\n"
        "    <logPath></logPath>\n"
        f"    <logLevel>{xml_escape(log_level)}</logLevel>\n"
        f"    <logCleaner>{xml_escape(log_cleaner)}</logCleaner>\n"
        "    <logToConsole></logToConsole>\n"
        f"    <retryConnectTime>{xml_escape(retry_connect_time)}</retryConnectTime>\n"
        "</hs_gateway>\n"
    )


def write_gateway_config_file(
    cli_ctx: CliContext,
    *,
    output: Path | None = None,
    private_key: Path | None = None,
    mobile: str | None = None,
    mobile_stdin: bool = False,
    mobile_prompt: bool = False,
    country_code: str = "CHN",
    trade_source: str = "HKG",
    env: str = "prod",
    listen_ip: str = "127.0.0.1",
    http_port: int = 11111,
    tcp_port: int = 11112,
    remember_password: bool = True,
    log_level: str | None = None,
    log_cleaner: int | None = None,
    retry_connect_time: int | None = None,
    sync_cli_config: bool = True,
    force: bool = False,
) -> tuple[dict[str, Any], str]:
    """Write gateway-config.xml (0600) and optionally sync CLI config.toml."""
    cfg_path = resolve_config_path(cli_ctx.config_file)
    out_path = (
        output.expanduser()
        if output is not None
        else cfg_path.parent / "gateway-config.xml"
    )
    priv_path = (
        private_key.expanduser()
        if private_key is not None
        else cfg_path.parent / "keys" / "rsa_private_pkcs8.pem"
    )

    if out_path.exists() and not force:
        raise ValidationError(
            f"Gateway config file already exists: {out_path}",
            code="FILE_EXISTS",
            hint="Pass --force to overwrite existing gateway-config.xml",
            details={"gateway_config_path": str(out_path)},
        )

    env_clean = env.strip().lower()
    if env_clean not in ("prod", "test"):
        raise ValidationError(
            f"Invalid --env '{env}' (expected 'prod' or 'test')",
            code="INVALID_ENV",
        )

    trade_source_clean = trade_source.strip().upper()
    if trade_source_clean not in ("CHN", "HKG"):
        raise ValidationError(
            f"Invalid --trade-source '{trade_source}' (expected 'CHN' or 'HKG')",
            code="INVALID_TRADE_SOURCE",
        )

    country_code_clean = country_code.strip()
    if not country_code_clean:
        raise ValidationError("Country code cannot be empty", code="INVALID_COUNTRY_CODE")

    listen_ip_clean = listen_ip.strip()
    if not listen_ip_clean:
        raise ValidationError("Listen IP cannot be empty", code="INVALID_LISTEN_IP")

    if not (1 <= http_port <= 65535) or not (1 <= tcp_port <= 65535):
        raise ValidationError(
            "HTTP and TCP ports must be between 1 and 65535",
            code="INVALID_PORT",
        )

    if log_cleaner is not None and log_cleaner < 1:
        raise ValidationError(
            "--log-cleaner must be >= 1 day",
            code="INVALID_LOG_CLEANER",
        )
    if retry_connect_time is not None and retry_connect_time < 30:
        raise ValidationError(
            "--retry-connect-time must be >= 30 seconds",
            code="INVALID_RETRY_CONNECT_TIME",
        )
    normalized_log_level_arg = _normalize_log_level(log_level) if log_level is not None else None

    mobile_sources = sum([mobile is not None, mobile_stdin, mobile_prompt])
    if mobile_sources > 1:
        raise ValidationError(
            "Pass at most one of --mobile, --mobile-stdin, or --mobile-prompt",
            code="CONFLICTING_OPTIONS",
        )

    existing_fields = _read_gateway_xml_fields(out_path) if out_path.exists() and force else {}

    if mobile_prompt:
        if sys.stdin.isatty():
            resolved_mobile = str(
                typer.prompt(
                    "Huasheng login mobile number",
                    default="",
                    show_default=False,
                    hide_input=True,
                    err=True,
                )
            ).strip()
        else:
            sys.stderr.write("Huasheng login mobile number: ")
            sys.stderr.flush()
            resolved_mobile = sys.stdin.readline().strip()
        if not resolved_mobile:
            raise ValidationError(
                "Mobile number cannot be empty",
                code="MISSING_MOBILE",
            )
        mobile_placeholder = False
    elif mobile_stdin:
        resolved_mobile = sys.stdin.read().strip()
        if not resolved_mobile:
            raise ValidationError(
                "No mobile number received on stdin",
                code="MISSING_MOBILE",
            )
        mobile_placeholder = False
    elif mobile is not None:
        resolved_mobile = mobile.strip()
        if not resolved_mobile:
            raise ValidationError(
                "Mobile number cannot be empty",
                code="MISSING_MOBILE",
            )
        mobile_placeholder = False
    else:
        existing_mobile = existing_fields.get("mobile", "")
        if existing_mobile and existing_mobile != MOBILE_PLACEHOLDER:
            resolved_mobile = existing_mobile
            mobile_placeholder = False
        else:
            resolved_mobile = MOBILE_PLACEHOLDER
            mobile_placeholder = True

    resolved_cache = (
        existing_fields.get("rememberPasswordCache", "") if remember_password else ""
    )
    resolved_log_level = (
        normalized_log_level_arg
        if normalized_log_level_arg is not None
        else existing_fields.get("logLevel", "")
    )
    resolved_log_cleaner = (
        str(log_cleaner) if log_cleaner is not None else existing_fields.get("logCleaner", "")
    )
    resolved_retry_connect_time = (
        str(retry_connect_time)
        if retry_connect_time is not None
        else existing_fields.get("retryConnectTime", "")
    )

    domain = PROD_GATEWAY_DOMAIN if env_clean == "prod" else TEST_GATEWAY_DOMAIN
    xml_text = _render_gateway_xml(
        domain=domain,
        private_key_path=priv_path,
        mobile=resolved_mobile,
        country_code=country_code_clean,
        trade_source=trade_source_clean,
        listen_ip=listen_ip_clean,
        http_port=http_port,
        tcp_port=tcp_port,
        remember_password=remember_password,
        remember_password_cache=resolved_cache,
        log_level=resolved_log_level,
        log_cleaner=resolved_log_cleaner,
        retry_connect_time=resolved_retry_connect_time,
    )
    _write_secure_file(out_path, xml_text.encode("utf-8"), 0o600)

    if sync_cli_config:
        synced_cfg = HuashengConfig.load(
            config_file=cli_ctx.config_file,
            overrides={
                "host": listen_ip_clean,
                "http_port": http_port,
                "tcp_port": tcp_port,
                "env": env_clean,
            },
        )
        cli_cfg_saved = str(synced_cfg.save())
    else:
        cli_cfg_saved = str(cfg_path)

    mobile_prompt_cmd = _build_mobile_prompt_cmd(
        {"countryCode": country_code_clean, "tradeSource": trade_source_clean}
    )
    next_user_action = (
        "Run `huasheng setup gateway-install` to download HSOpenAPIGateway and link `config.xml`"
        + (
            f", run `{mobile_prompt_cmd}` to enter your mobile number locally"
            if mobile_placeholder
            else ""
        )
        + ", launch it with `huasheng gateway start` (or `huasheng onboard`) and "
        "complete SMS device binding if prompted, then run `huasheng auth login` in terminal."
    )

    payload: dict[str, Any] = {
        "gateway_config_path": str(out_path),
        "private_key_path": str(priv_path),
        "private_key_exists": priv_path.exists(),
        "env": env_clean,
        "domain": domain,
        "listen_ip": listen_ip_clean,
        "http_port": http_port,
        "tcp_port": tcp_port,
        "country_code": country_code_clean,
        "trade_source": trade_source_clean,
        "remember_password": remember_password,
        "password_cached": bool(resolved_cache),
        "log_level": resolved_log_level,
        "log_cleaner": resolved_log_cleaner,
        "retry_connect_time": resolved_retry_connect_time,
        "mobile_configured": not mobile_placeholder,
        "mobile_placeholder": mobile_placeholder,
        "cli_config_synced": sync_cli_config,
        "cli_config_path": cli_cfg_saved,
        "gateway_download_url": OFFICIAL_GATEWAY_DOWNLOAD_URL,
        "next_step": {
            "title": "Install & start HSOpenAPIGateway, then run TradeLogin",
            "user_action": next_user_action,
            "command": "huasheng --format json setup gateway-install",
        },
    }
    return payload, env_clean


def install_gateway_binary(
    cfg_path: Path,
    *,
    install_dir: Path | None = None,
    archive: Path | None = None,
    url: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Download/extract HSOpenAPIGateway for the current OS and link `config.xml`."""
    plat = _normalize_platform(sys.platform)
    pkg = GATEWAY_PACKAGES[plat]
    target_dir = install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
    binary_name = _gateway_binary_name(plat)
    binary_path = target_dir / binary_name
    dmg_path = target_dir / pkg["local_name"]

    archive_path: Path | None = None
    if archive is not None:
        archive_path = archive.expanduser()
        if not archive_path.is_file():
            raise ValidationError(
                f"Archive file not found: {archive_path}",
                code="ARCHIVE_NOT_FOUND",
            )

    kind = (
        _infer_archive_kind(archive_path, pkg["kind"])
        if archive_path is not None
        else pkg["kind"]
    )
    default_url = f"{GATEWAY_DOWNLOAD_BASE}{pkg['filename']}"
    download_url = url.strip() if url is not None and url.strip() else default_url

    is_dmg = kind == "dmg"
    installed_target = dmg_path if is_dmg else binary_path
    already_installed = installed_target.is_file() and not force

    target_dir.mkdir(parents=True, exist_ok=True)

    if not already_installed:
        tmp_download: Path | None = None
        staging_dir: Path | None = None
        try:
            if archive_path is not None:
                src_archive = archive_path
            else:
                fd, tmp_name = tempfile.mkstemp(
                    dir=target_dir,
                    prefix=".gateway-download-",
                    suffix=f".{kind}",
                )
                os.close(fd)
                tmp_download = Path(tmp_name)
                try:
                    with (
                        httpx.stream(
                            "GET",
                            download_url,
                            follow_redirects=True,
                            timeout=180.0,
                        ) as resp,
                        tmp_download.open("wb") as fh,
                    ):
                        resp.raise_for_status()
                        for chunk in resp.iter_bytes():
                            fh.write(chunk)
                except (httpx.HTTPError, OSError) as exc:
                    raise GatewayError(
                        f"Failed to download HSOpenAPIGateway from {download_url}: {exc}",
                        code="GATEWAY_DOWNLOAD_FAILED",
                        hint=(
                            f"Download manually from {OFFICIAL_GATEWAY_DOWNLOAD_URL} and "
                            "pass --archive <path>"
                        ),
                    ) from exc
                src_archive = tmp_download

            if is_dmg:
                if tmp_download is not None:
                    os.replace(tmp_download, dmg_path)
                    tmp_download = None
                elif src_archive.resolve() != dmg_path.resolve():
                    shutil.copy2(src_archive, dmg_path)
            else:
                staging_dir = Path(tempfile.mkdtemp(dir=target_dir, prefix=".gateway-extract-"))
                if kind == "zip":
                    _extract_zip_safely(src_archive, staging_dir)
                else:
                    _extract_tar_gz_safely(src_archive, staging_dir)

                candidates = [
                    p
                    for p in staging_dir.rglob(binary_name)
                    if p.is_file() and not p.is_symlink()
                ]
                if not candidates:
                    raise ValidationError(
                        f"Expected binary '{binary_name}' not found in archive",
                        code="GATEWAY_BINARY_NOT_FOUND",
                    )
                shutil.move(str(candidates[0]), str(binary_path))
                os.chmod(binary_path, 0o755)
        finally:
            if tmp_download is not None and tmp_download.exists():
                tmp_download.unlink(missing_ok=True)
            if staging_dir is not None and staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)

    source_xml = cfg_path.parent / "gateway-config.xml"
    dest_xml = target_dir / "config.xml"
    config_linked = _link_gateway_config(source_xml, dest_xml, plat)
    xml_fields = _read_gateway_xml_fields(source_xml) if config_linked else {}
    mobile_placeholder = _has_mobile_placeholder(source_xml) if config_linked else False
    mobile_prompt_cmd = _build_mobile_prompt_cmd(xml_fields)

    if is_dmg:
        next_step: dict[str, str] = {
            "title": "Install HSOpenAPIGateway macOS GUI from .dmg",
            "user_action": (
                f"Open `{dmg_path}`, install HSOpenAPIGateway, import your RSA private key "
                f"and settings from `{source_xml}`, start Gateway, then run "
                "`huasheng auth login` in terminal."
            ),
            "command": f"open {dmg_path}",
        }
    elif not config_linked:
        next_step = {
            "title": "Generate gateway-config.xml",
            "user_action": (
                "Run `huasheng setup gateway-config` first, then re-run "
                "`huasheng setup gateway-install` to link `config.xml`."
            ),
            "command": "huasheng --format json setup gateway-config",
        }
    elif mobile_placeholder:
        next_step = {
            "title": "Enter mobile number locally and start HSOpenAPIGateway",
            "user_action": (
                f"Run `huasheng onboard` (or `{mobile_prompt_cmd}` + `huasheng gateway start`) "
                "in your terminal to enter your login mobile number, complete SMS device binding, "
                "and run `huasheng auth login`."
            ),
            "command": mobile_prompt_cmd,
        }
    else:
        next_step = {
            "title": "Start HSOpenAPIGateway and run TradeLogin",
            "user_action": (
                "Run `huasheng gateway start` (or `huasheng gateway start -d` if already bound) "
                "in your terminal, then run `huasheng auth login`."
            ),
            "command": "huasheng setup gateway-start",
        }

    return {
        "install_dir": str(target_dir),
        "binary_path": str(installed_target),
        "platform": plat,
        "download_url": None if archive_path is not None else download_url,
        "archive": str(archive_path) if archive_path is not None else None,
        "already_installed": already_installed,
        "manual_install_required": is_dmg,
        "config_xml_path": str(dest_xml),
        "config_linked": config_linked,
        "mobile_placeholder": mobile_placeholder,
        "start_command": "huasheng setup gateway-start",
        "next_step": next_step,
    }


def run_bootstrap(
    cli_ctx: CliContext,
    *,
    country_code: str = "CHN",
    trade_source: str = "HKG",
    env: str = "prod",
    listen_ip: str = "127.0.0.1",
    http_port: int = 11111,
    tcp_port: int = 11112,
    remember_password: bool = True,
    install_dir: Path | None = None,
    archive: Path | None = None,
    url: str | None = None,
    detect_ip: bool = True,
    skip_gateway_install: bool = False,
    force_config: bool = False,
) -> tuple[dict[str, Any], str]:
    """One-shot idempotent environment preparation for AI agents and scripts."""
    cfg_path = resolve_config_path(cli_ctx.config_file)
    keys_dir = cfg_path.parent / "keys"
    gw_cfg_path = cfg_path.parent / "gateway-config.xml"

    key_info = ensure_keypair(keys_dir, force=False)
    public_ip = detect_public_ip() if detect_ip else None

    if not gw_cfg_path.is_file() or force_config:
        cfg_payload, resolved_env = write_gateway_config_file(
            cli_ctx,
            output=gw_cfg_path,
            private_key=Path(key_info["private_key_path"]),
            country_code=country_code,
            trade_source=trade_source,
            env=env,
            listen_ip=listen_ip,
            http_port=http_port,
            tcp_port=tcp_port,
            remember_password=remember_password,
            sync_cli_config=True,
            force=gw_cfg_path.is_file(),
        )
    else:
        existing_fields = _read_gateway_xml_fields(gw_cfg_path)
        if not cfg_path.is_file():
            synced_cfg = HuashengConfig.load(
                config_file=cli_ctx.config_file,
                overrides={
                    "host": listen_ip,
                    "http_port": http_port,
                    "tcp_port": tcp_port,
                    "env": env,
                },
            )
            cli_cfg_saved = str(synced_cfg.save())
            resolved_env = synced_cfg.env
        else:
            loaded_cfg = cli_ctx.load_config()
            cli_cfg_saved = str(cfg_path)
            resolved_env = loaded_cfg.env
        mobile_placeholder = _has_mobile_placeholder(gw_cfg_path)
        cfg_payload = {
            "gateway_config_path": str(gw_cfg_path),
            "cli_config_path": cli_cfg_saved,
            "country_code": existing_fields.get("countryCode") or country_code,
            "trade_source": existing_fields.get("tradeSource") or trade_source,
            "env": resolved_env,
            "remember_password": existing_fields.get("rememberPassword") == "1",
            "password_cached": bool(existing_fields.get("rememberPasswordCache")),
            "mobile_configured": not mobile_placeholder,
            "mobile_placeholder": mobile_placeholder,
        }

    if skip_gateway_install:
        plat = _normalize_platform(sys.platform)
        target_dir = install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
        bin_name = (
            GATEWAY_PACKAGES["darwin"]["local_name"]
            if plat == "darwin"
            else _gateway_binary_name(plat)
        )
        bin_path = target_dir / bin_name
        dest_xml = target_dir / "config.xml"
        gw_payload: dict[str, Any] = {
            "install_dir": str(target_dir),
            "binary_path": str(bin_path),
            "installed": bin_path.is_file(),
            "already_installed": bin_path.is_file(),
            "manual_install_required": plat == "darwin",
            "config_xml_path": str(dest_xml),
            "config_linked": dest_xml.exists(),
        }
    else:
        inst = install_gateway_binary(
            cfg_path,
            install_dir=install_dir,
            archive=archive,
            url=url,
            force=False,
        )
        gw_payload = {
            "install_dir": inst["install_dir"],
            "binary_path": inst["binary_path"],
            "installed": Path(inst["binary_path"]).is_file(),
            "already_installed": inst["already_installed"],
            "manual_install_required": inst["manual_install_required"],
            "config_xml_path": inst["config_xml_path"],
            "config_linked": inst["config_linked"],
        }

    with cli_ctx.create_client() as client:
        diag = probe_gateway_channels(client, gateway_dir=Path(gw_payload["install_dir"]))
    health = diag["health"]
    logged_in = bool(diag["logged_in"])
    auth_reason = diag["auth_reason"]
    market_data_ok = bool(diag["market_data_ok"])

    if health["http_reachable"] and logged_in and market_data_ok:
        stage = "ready"
    elif health["http_reachable"] and logged_in:
        stage = "degraded"
    elif health["http_reachable"]:
        stage = "need_trade_login"
    else:
        stage = "need_gateway_start"

    human_actions: list[dict[str, str]] = []
    if stage == "degraded":
        human_actions.append(
            {
                "step": "inspect_quote_channel",
                "title": "Inspect degraded market-data channel (trade channel is healthy)",
                "command": "huasheng gateway logs --level WARNING -n 50",
                "detail": (
                    "Trade routes and `huasheng portfolio` (via pure-Huasheng position_fallback) "
                    "still work. Check WARNING logs; if `10009:login overtime or invalid` "
                    "persists, run `huasheng onboard` to refresh Gateway login cache."
                ),
            }
        )
    elif stage != "ready":
        if not health["http_reachable"]:
            ip_note = (
                f" and add `{public_ip}` to the IP whitelist"
                if public_ip
                else " and add this machine's public egress IPv4 to the IP whitelist"
            )
            human_actions.append(
                {
                    "step": "portal_setup",
                    "title": "Upload public key and IP whitelist in Huasheng Developer Portal",
                    "detail": f"Open {OFFICIAL_PORTAL_URL}, upload `keys.public_key_pem`{ip_note}.",
                }
            )
            human_actions.append(
                {
                    "step": "onboard_terminal",
                    "title": (
                        "Run interactive terminal wizard for mobile, SMS binding, and TradeLogin"
                    ),
                    "command": "huasheng onboard",
                    "detail": (
                        "Run `huasheng onboard` in your local terminal to enter your mobile "
                        "number securely, complete one-time SMS device binding, and enter your "
                        "6-digit Trade PIN."
                    ),
                }
            )
        else:
            human_actions.append(
                {
                    "step": "trade_login",
                    "title": "Authenticate 6-digit Trade PIN in local terminal",
                    "command": "huasheng auth login",
                    "detail": "Run `huasheng auth login` in your local terminal.",
                }
            )

    payload: dict[str, Any] = {
        "stage": stage,
        "ready": stage == "ready",
        "trade_ready": bool(health["http_reachable"] and logged_in),
        "market_data_ready": market_data_ok,
        "channels": diag["channels"],
        "keys": {
            "created": key_info["created"],
            "public_key_path": key_info["public_key_path"],
            "public_key_pem": key_info["public_key_pem"],
            "public_key_base64": key_info["public_key_base64"],
            "private_key_path": key_info["private_key_path"],
        },
        "network": {
            "public_egress_ip": public_ip,
            "ip_whitelist_hint": IP_WHITELIST_HINT,
            "http_reachable": health["http_reachable"],
            "tcp_reachable": health["tcp_reachable"],
            "logged_in": logged_in,
            "auth_reason": auth_reason,
        },
        "config": {
            "gateway_config_path": cfg_payload["gateway_config_path"],
            "cli_config_path": cfg_payload["cli_config_path"],
            "country_code": cfg_payload["country_code"],
            "trade_source": cfg_payload["trade_source"],
            "env": cfg_payload["env"],
            "remember_password": cfg_payload["remember_password"],
            "password_cached": cfg_payload["password_cached"],
            "mobile_configured": cfg_payload["mobile_configured"],
            "mobile_placeholder": cfg_payload["mobile_placeholder"],
        },
        "gateway": gw_payload,
        "portal_url": OFFICIAL_PORTAL_URL,
        "human_actions": human_actions,
        "next_step": _build_doctor_next_step(
            stage,
            gateway_installed=bool(gw_payload["installed"]),
        ),
    }
    return payload, resolved_env


def doctor_cmd(
    ctx: typer.Context,
    keys_dir: Path | None = typer.Option(
        None,
        "--keys-dir",
        help="Directory to inspect for RSA-1024 PKCS#8 keys.",
    ),
    detect_ip: bool = typer.Option(
        False,
        "--detect-ip/--no-detect-ip",
        help="Probe this machine's public egress IPv4 for Developer Portal IP whitelist checks.",
    ),
) -> None:
    """Inspect local config, RSA keys, Gateway reachability, and TradeLogin readiness."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg_path = resolve_config_path(cli_ctx.config_file)
        keys_path = keys_dir.expanduser() if keys_dir is not None else cfg_path.parent / "keys"
        gw_cfg_path = cfg_path.parent / "gateway-config.xml"
        priv_key_path = keys_path / "rsa_private_pkcs8.pem"
        pub_key_path = keys_path / "rsa_public.pem"
        gw_install_dir = _gateway_dir(cfg_path)
        gw_binary_name = (
            GATEWAY_PACKAGES["darwin"]["local_name"]
            if sys.platform == "darwin"
            else GATEWAY_BINARY_NAME
        )
        gw_binary_path = gw_install_dir / gw_binary_name

        config_exists = cfg_path.exists()
        private_key_exists = priv_key_path.exists()
        public_key_exists = pub_key_path.exists()
        gateway_config_exists = gw_cfg_path.exists()
        gateway_installed = gw_binary_path.is_file()
        xml_fields = _read_gateway_xml_fields(gw_cfg_path) if gateway_config_exists else {}
        mobile_configured = gateway_config_exists and not _has_mobile_placeholder(gw_cfg_path)
        remember_password = xml_fields.get("rememberPassword") == "1"
        password_cached = bool(xml_fields.get("rememberPasswordCache"))

        with cli_ctx.create_client() as client:
            cfg = client.config
            diag = probe_gateway_channels(client, gateway_dir=gw_install_dir)
        health = diag["health"]
        logged_in = bool(diag["logged_in"])
        auth_reason = diag["auth_reason"]
        market_data_ok = bool(diag["market_data_ok"])

        if health["http_reachable"] and logged_in and market_data_ok:
            stage = "ready"
        elif health["http_reachable"] and logged_in:
            stage = "degraded"
        elif health["http_reachable"]:
            stage = "need_trade_login"
        elif config_exists or private_key_exists or gateway_config_exists:
            stage = "need_gateway_start"
        else:
            stage = "need_gateway_setup"

        pin_saved, pin_source = has_saved_trade_pin(state_dir=cfg.state_dir)
        checks: dict[str, Any] = {
            "config_path": str(cfg_path),
            "config_exists": config_exists,
            "keys_dir": str(keys_path),
            "private_key_path": str(priv_key_path),
            "private_key_exists": private_key_exists,
            "public_key_path": str(pub_key_path),
            "public_key_exists": public_key_exists,
            "gateway_config_path": str(gw_cfg_path),
            "gateway_config_exists": gateway_config_exists,
            "mobile_configured": mobile_configured,
            "remember_password": remember_password,
            "password_cached": password_cached,
            "pin_saved": pin_saved,
            "pin_source": pin_source or ("env" if cfg.trade_pin else None),
            "auto_trade_login": cfg.auto_trade_login,
            "gateway_install_dir": str(gw_install_dir),
            "gateway_binary_path": str(gw_binary_path),
            "gateway_installed": gateway_installed,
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
        }
        if detect_ip:
            checks["public_egress_ip"] = detect_public_ip()

        payload: dict[str, Any] = {
            "stage": stage,
            "ready": stage == "ready",
            "trade_ready": bool(health["http_reachable"] and logged_in),
            "market_data_ready": market_data_ok,
            "channels": diag["channels"],
            "cli_version": __version__,
            "platform": sys.platform,
            "python_version": platform.python_version(),
            "checks": checks,
            "next_step": _build_doctor_next_step(stage, gateway_installed=gateway_installed),
            "official_links": {
                "docs": OFFICIAL_DOCS_URL,
                "guidelines": OFFICIAL_GUIDELINES_URL,
                "developer_portal": OFFICIAL_PORTAL_URL,
                "gateway_download": OFFICIAL_GATEWAY_DOWNLOAD_URL,
            },
        }
        return payload, cfg.env, False, 1

    run_cli_action(ctx, "doctor", _run)


@setup_app.command("keygen")
def setup_keygen(
    ctx: typer.Context,
    output_dir: Path | None = typer.Option(
        None,
        "--output-dir",
        help="Target directory for generated RSA-1024 PKCS#8 keys.",
    ),
    detect_ip: bool = typer.Option(
        True,
        "--detect-ip/--no-detect-ip",
        help="Detect this machine's public egress IPv4 for the Developer Portal whitelist.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite existing RSA keypair files.",
    ),
) -> None:
    """Generate an unencrypted RSA-1024 PKCS#8 keypair for Huasheng OpenAPI."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        cfg_path = resolve_config_path(cli_ctx.config_file)
        target_dir = output_dir.expanduser() if output_dir is not None else cfg_path.parent / "keys"
        priv_path = target_dir / "rsa_private_pkcs8.pem"
        pub_path = target_dir / "rsa_public.pem"

        if (priv_path.exists() or pub_path.exists()) and not force:
            raise ValidationError(
                "RSA key files already exist",
                code="KEYS_ALREADY_EXIST",
                hint=(
                    "Pass --force to overwrite existing keys "
                    "(only if not yet bound to Huasheng Developer Portal)"
                ),
                details={
                    "private_key_path": str(priv_path),
                    "public_key_path": str(pub_path),
                },
            )

        key_info = ensure_keypair(target_dir, force=True)
        public_ip = detect_public_ip() if detect_ip else None

        payload: dict[str, Any] = {
            "private_key_path": key_info["private_key_path"],
            "public_key_path": key_info["public_key_path"],
            "public_key_pem": key_info["public_key_pem"],
            "public_key_base64": key_info["public_key_base64"],
            "key_bits": 1024,
            "format": "PKCS#8 (unencrypted)",
            "public_egress_ip": public_ip,
            "ip_whitelist_hint": IP_WHITELIST_HINT,
            "portal_url": OFFICIAL_PORTAL_URL,
            "next_step": {
                "title": "Upload public key and IP whitelist to Huasheng Developer Portal",
                "user_action": (
                    "Log in to the Huasheng Developer Portal, upload the public key from "
                    "`public_key_path` (or paste `public_key_pem` / `public_key_base64`), "
                    "and add `public_egress_ip` to the IP whitelist."
                ),
                "command": f"huasheng --format json setup gateway-config --private-key {priv_path}",
            },
        }
        return payload, cfg.env, False, 1

    run_cli_action(ctx, "setup keygen", _run)


@setup_app.command("gateway-config")
def setup_gateway_config(
    ctx: typer.Context,
    output: Path | None = typer.Option(
        None,
        "--output",
        help="Destination path for HSOpenAPIGateway XML config.",
    ),
    private_key: Path | None = typer.Option(
        None,
        "--private-key",
        help="Path to unencrypted RSA-1024 PKCS#8 private key PEM.",
    ),
    mobile: str | None = typer.Option(
        None,
        "--mobile",
        help="Huasheng login mobile number (never echoed to output).",
    ),
    mobile_stdin: bool = typer.Option(
        False,
        "--mobile-stdin",
        help="Read Huasheng login mobile number securely from stdin.",
    ),
    mobile_prompt: bool = typer.Option(
        False,
        "--mobile-prompt",
        help="Prompt interactively for Huasheng login mobile number (hidden input).",
    ),
    country_code: str = typer.Option(
        "CHN",
        "--country-code",
        help="Mobile country code (e.g. CHN, HKG, +86, +852).",
    ),
    trade_source: str = typer.Option(
        "HKG",
        "--trade-source",
        help="Trade service route source: HKG (international/HK, default) or CHN (mainland).",
    ),
    env: str = typer.Option(
        "prod",
        "--env",
        help="Gateway environment: prod or test.",
    ),
    listen_ip: str = typer.Option(
        "127.0.0.1",
        "--listen-ip",
        help="Gateway local listen IP.",
    ),
    http_port: int = typer.Option(
        11111,
        "--http-port",
        help="Gateway local HTTP RPC port (1-65535).",
    ),
    tcp_port: int = typer.Option(
        11112,
        "--tcp-port",
        help="Gateway local TCP push port (1-65535).",
    ),
    remember_password: bool = typer.Option(
        True,
        "--remember-password/--no-remember-password",
        help="Enable Gateway password cache so restarts after initial SMS binding auto-login.",
    ),
    log_level: str | None = typer.Option(
        None,
        "--log-level",
        help="Gateway log level: 0/INFO, 1/WARNING, 2/ERROR, or 3/FATAL.",
    ),
    log_cleaner: int | None = typer.Option(
        None,
        "--log-cleaner",
        help="Auto-delete Gateway logs older than N days (>= 1; Gateway default is 15).",
    ),
    retry_connect_time: int | None = typer.Option(
        None,
        "--retry-connect-time",
        help="Reconnect timeout in seconds before Gateway exits (>= 30; CLI default is 300).",
    ),
    sync_cli_config: bool = typer.Option(
        True,
        "--sync-cli-config/--no-sync-cli-config",
        help="Also save host, ports, and env to huasheng config.toml.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite existing gateway-config.xml.",
    ),
) -> None:
    """Generate HSOpenAPIGateway config.xml and optionally sync CLI config.toml."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        payload, env_clean = write_gateway_config_file(
            cli_ctx,
            output=output,
            private_key=private_key,
            mobile=mobile,
            mobile_stdin=mobile_stdin,
            mobile_prompt=mobile_prompt,
            country_code=country_code,
            trade_source=trade_source,
            env=env,
            listen_ip=listen_ip,
            http_port=http_port,
            tcp_port=tcp_port,
            remember_password=remember_password,
            log_level=log_level,
            log_cleaner=log_cleaner,
            retry_connect_time=retry_connect_time,
            sync_cli_config=sync_cli_config,
            force=force,
        )
        return payload, env_clean, False, 1

    run_cli_action(ctx, "setup gateway-config", _run)


@setup_app.command("gateway-install")
def setup_gateway_install(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Target directory for HSOpenAPIGateway installation.",
    ),
    archive: Path | None = typer.Option(
        None,
        "--archive",
        help="Install HSOpenAPIGateway from a local archive file instead of downloading.",
    ),
    url: str | None = typer.Option(
        None,
        "--url",
        help="Override official HSOpenAPIGateway download URL.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Re-download and overwrite existing HSOpenAPIGateway binary.",
    ),
) -> None:
    """Download/extract HSOpenAPIGateway for the current OS and link `config.xml`."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        cfg_path = resolve_config_path(cli_ctx.config_file)
        payload = install_gateway_binary(
            cfg_path,
            install_dir=install_dir,
            archive=archive,
            url=url,
            force=force,
        )
        return payload, cfg.env, False, 1

    run_cli_action(ctx, "setup gateway-install", _run)


@setup_app.command("bootstrap")
def setup_bootstrap(
    ctx: typer.Context,
    country_code: str = typer.Option(
        "CHN",
        "--country-code",
        help="Mobile country code (e.g. CHN, HKG, +86, +852).",
    ),
    trade_source: str = typer.Option(
        "HKG",
        "--trade-source",
        help="Trade service route source: HKG (international/HK, default) or CHN (mainland).",
    ),
    env: str = typer.Option(
        "prod",
        "--env",
        help="Gateway environment: prod or test.",
    ),
    listen_ip: str = typer.Option(
        "127.0.0.1",
        "--listen-ip",
        help="Gateway local listen IP.",
    ),
    http_port: int = typer.Option(
        11111,
        "--http-port",
        help="Gateway local HTTP RPC port (1-65535).",
    ),
    tcp_port: int = typer.Option(
        11112,
        "--tcp-port",
        help="Gateway local TCP push port (1-65535).",
    ),
    remember_password: bool = typer.Option(
        True,
        "--remember-password/--no-remember-password",
        help="Enable Gateway password cache for automatic relogin after initial SMS binding.",
    ),
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Target directory for HSOpenAPIGateway installation.",
    ),
    archive: Path | None = typer.Option(
        None,
        "--archive",
        help="Install HSOpenAPIGateway from a local archive file instead of downloading.",
    ),
    url: str | None = typer.Option(
        None,
        "--url",
        help="Override official HSOpenAPIGateway download URL.",
    ),
    detect_ip: bool = typer.Option(
        True,
        "--detect-ip/--no-detect-ip",
        help="Detect this machine's public egress IPv4 for Developer Portal IP whitelist.",
    ),
    skip_gateway_install: bool = typer.Option(
        False,
        "--skip-gateway-install",
        help="Skip downloading/installing the HSOpenAPIGateway binary.",
    ),
    force_config: bool = typer.Option(
        False,
        "--force-config",
        help="Overwrite existing gateway-config.xml (preserving real mobile and password cache).",
    ),
) -> None:
    """One-shot idempotent setup: keygen + public IP + gateway-config + gateway-install."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        payload, resolved_env = run_bootstrap(
            cli_ctx,
            country_code=country_code,
            trade_source=trade_source,
            env=env,
            listen_ip=listen_ip,
            http_port=http_port,
            tcp_port=tcp_port,
            remember_password=remember_password,
            install_dir=install_dir,
            archive=archive,
            url=url,
            detect_ip=detect_ip,
            skip_gateway_install=skip_gateway_install,
            force_config=force_config,
        )
        return payload, resolved_env, False, 1

    run_cli_action(ctx, "setup bootstrap", _run)


@setup_app.command("gateway-start")
def setup_gateway_start(
    ctx: typer.Context,
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Directory where HSOpenAPIGateway is installed.",
    ),
) -> None:
    """Start HSOpenAPIGateway interactively in the foreground (run inside tmux/screen).

    This command launches the interactive HSOpenAPIGateway console directly and
    bypasses the JSON output envelope on success.
    """
    cli_ctx = get_cli_context(ctx)
    try:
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
        if _has_mobile_placeholder(config_xml):
            prompt_cmd = _build_mobile_prompt_cmd(_read_gateway_xml_fields(config_xml))
            raise ValidationError(
                "Gateway config.xml still contains placeholder mobile number (YOUR_MOBILE_NUMBER)",
                code="MOBILE_NOT_CONFIGURED",
                hint=f"Run `{prompt_cmd}` in your terminal first.",
                details={"config_xml_path": str(config_xml)},
            )
    except HuashengError as exc:
        emit_error(cli_ctx, exc, command="setup gateway-start")
        return

    os.chdir(target_dir)
    if plat == "win32":
        rc = subprocess.call([str(binary_path)])
        raise typer.Exit(code=rc)
    os.execv(str(binary_path), [str(binary_path)])


def register_setup_commands(root_app: typer.Typer) -> None:
    """Register `doctor` and `setup` commands on the root CLI app."""
    root_app.command("doctor")(doctor_cmd)
    root_app.add_typer(setup_app, name="setup")


__all__ = [
    "GATEWAY_BINARY_NAME",
    "GATEWAY_DOWNLOAD_BASE",
    "GATEWAY_PACKAGES",
    "IP_WHITELIST_HINT",
    "MOBILE_PLACEHOLDER",
    "OFFICIAL_DOCS_URL",
    "OFFICIAL_GATEWAY_DOWNLOAD_URL",
    "OFFICIAL_GUIDELINES_URL",
    "OFFICIAL_PORTAL_URL",
    "PROD_GATEWAY_DOMAIN",
    "PUBLIC_IP_ENDPOINTS",
    "TEST_GATEWAY_DOMAIN",
    "_build_mobile_prompt_cmd",
    "_gateway_binary_name",
    "_gateway_dir",
    "_has_mobile_placeholder",
    "_normalize_platform",
    "_read_gateway_xml_fields",
    "detect_public_ip",
    "doctor_cmd",
    "ensure_keypair",
    "install_gateway_binary",
    "register_setup_commands",
    "run_bootstrap",
    "setup_app",
    "setup_bootstrap",
    "setup_gateway_config",
    "setup_gateway_install",
    "setup_gateway_start",
    "setup_keygen",
    "write_gateway_config_file",
]
