"""Onboarding diagnostic and setup CLI commands (`huasheng doctor`, `huasheng setup ...`)."""

from __future__ import annotations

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
from huasheng.cli.output import CliContext, emit_error, get_cli_context, run_cli_action
from huasheng.config import HuashengConfig, resolve_config_path
from huasheng.constants import ExchangeType
from huasheng.crypto import generate_rsa_1024_pkcs8_keypair
from huasheng.errors import AuthError, GatewayError, HuashengError, ValidationError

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
    for tag in ("mobile", "countryCode", "tradeSource", "domain"):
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
    ts = xml_fields.get("tradeSource") or "CHN"
    return (
        f"huasheng setup gateway-config --force "
        f"--country-code {cc} --trade-source {ts} --mobile-prompt"
    )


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
                "Ask the user to start HSOpenAPIGateway in their own terminal (ideally inside "
                "tmux/screen) via `huasheng setup gateway-start` (or run "
                "`huasheng config init --host ... --http-port ... --tcp-port ...` if using a "
                "non-default host/port), then re-run `huasheng --format json doctor`."
            ),
            "user_action": (
                "Run `huasheng setup gateway-start` in your terminal (or tmux) and complete "
                "one-time SMS device binding if prompted."
            ),
            "command": "huasheng setup gateway-start",
        }
    return {
        "id": "gateway_setup",
        "title": "Complete Huasheng OpenAPI onboarding, RSA keys, and Gateway installation",
        "agent_action": (
            "Guide the user step by step: (1) confirm Huasheng OpenAPI permission approval on the "
            "Developer Portal, (2) run `huasheng --format json setup keygen`, (3) have the user "
            "upload the generated public key and fill the IP whitelist with this machine's public "
            "egress IP in the Developer Portal, (4) run `huasheng --format json setup "
            "gateway-config` (pass `--trade-source HKG` for international/HK routing), (5) run "
            "`huasheng --format json setup gateway-install` to download HSOpenAPIGateway and link "
            "`config.xml`, (6) ask the user to run `huasheng setup gateway-config --force "
            "--mobile-prompt` and `huasheng setup gateway-start` in their own terminal (or tmux), "
            "and (7) ask them to run `huasheng auth login` in terminal."
        ),
        "user_action": (
            "Apply for Huasheng OpenAPI access, generate RSA-1024 PKCS#8 keys, upload public key "
            "and IP whitelist, install and start HSOpenAPIGateway, then authenticate."
        ),
        "command": "huasheng --format json setup keygen",
    }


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
) -> str:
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
        "    <rememberPassword></rememberPassword>\n"
        "    <rememberPasswordCache></rememberPasswordCache>\n"
        f"    <tradeSource>{xml_escape(trade_source)}</tradeSource>\n"
        f"    <listenIp>{xml_escape(listen_ip)}</listenIp>\n"
        f"    <listenHttpPort>{http_port}</listenHttpPort>\n"
        f"    <listenTcpPort>{tcp_port}</listenTcpPort>\n"
        "    <logPath></logPath>\n"
        "    <logLevel></logLevel>\n"
        "    <logCleaner></logCleaner>\n"
        "    <logToConsole></logToConsole>\n"
        "</hs_gateway>\n"
    )


def doctor_cmd(
    ctx: typer.Context,
    keys_dir: Path | None = typer.Option(
        None,
        "--keys-dir",
        help="Directory to inspect for RSA-1024 PKCS#8 keys.",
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

        logged_in = False
        auth_reason: str | None = None
        with cli_ctx.create_client() as client:
            cfg = client.config
            health = client.health_check()
            if health["http_reachable"]:
                try:
                    client.account.query_margin_fund_info(ExchangeType.K)
                    logged_in = True
                except AuthError as exc:
                    auth_reason = exc.subtype
                except GatewayError as exc:
                    auth_reason = exc.subtype

        if health["http_reachable"] and logged_in:
            stage = "ready"
        elif health["http_reachable"]:
            stage = "need_trade_login"
        elif config_exists or private_key_exists or gateway_config_exists:
            stage = "need_gateway_start"
        else:
            stage = "need_gateway_setup"

        payload: dict[str, Any] = {
            "stage": stage,
            "ready": stage == "ready",
            "cli_version": __version__,
            "platform": sys.platform,
            "python_version": platform.python_version(),
            "checks": {
                "config_path": str(cfg_path),
                "config_exists": config_exists,
                "keys_dir": str(keys_path),
                "private_key_path": str(priv_key_path),
                "private_key_exists": private_key_exists,
                "public_key_path": str(pub_key_path),
                "public_key_exists": public_key_exists,
                "gateway_config_path": str(gw_cfg_path),
                "gateway_config_exists": gateway_config_exists,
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
            },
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

        priv_pem, pub_pem, pub_b64 = generate_rsa_1024_pkcs8_keypair()
        _write_secure_file(priv_path, priv_pem, 0o600)
        _write_secure_file(pub_path, pub_pem, 0o644)

        payload: dict[str, Any] = {
            "private_key_path": str(priv_path),
            "public_key_path": str(pub_path),
            "public_key_pem": pub_pem.decode("ascii"),
            "public_key_base64": pub_b64,
            "key_bits": 1024,
            "format": "PKCS#8 (unencrypted)",
            "portal_url": OFFICIAL_PORTAL_URL,
            "next_step": {
                "title": "Upload public key to Huasheng Developer Portal",
                "user_action": (
                    "Log in to the Huasheng Developer Portal and upload the public key "
                    "from `public_key_path` (or paste `public_key_pem` / `public_key_base64`)."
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
        "CHN",
        "--trade-source",
        help="Trade service route source: CHN or HKG.",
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

        mobile_sources = sum([mobile is not None, mobile_stdin, mobile_prompt])
        if mobile_sources > 1:
            raise ValidationError(
                "Pass at most one of --mobile, --mobile-stdin, or --mobile-prompt",
                code="CONFLICTING_OPTIONS",
            )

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
            existing_mobile = (
                _read_gateway_xml_fields(out_path).get("mobile", "")
                if out_path.exists() and force
                else ""
            )
            if existing_mobile and existing_mobile != MOBILE_PLACEHOLDER:
                resolved_mobile = existing_mobile
                mobile_placeholder = False
            else:
                resolved_mobile = MOBILE_PLACEHOLDER
                mobile_placeholder = True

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
            "Run `huasheng setup gateway-install` to download HSOpenAPIGateway and link "
            "`config.xml`"
            + (
                f", run `{mobile_prompt_cmd}` to enter your mobile number locally"
                if mobile_placeholder
                else ""
            )
            + ", launch it with `huasheng setup gateway-start` (ideally in tmux/screen) and "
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
                    f"Run `{mobile_prompt_cmd}` in your terminal to set your login mobile number, "
                    "then run `huasheng setup gateway-start` in your own terminal (or tmux), "
                    "complete SMS device binding, and run `huasheng auth login`."
                ),
                "command": mobile_prompt_cmd,
            }
        else:
            next_step = {
                "title": "Start HSOpenAPIGateway and run TradeLogin",
                "user_action": (
                    "Run `huasheng setup gateway-start` in your own terminal (ideally inside "
                    "tmux/screen), complete SMS device binding if prompted, then run "
                    "`huasheng auth login`."
                ),
                "command": "huasheng setup gateway-start",
            }

        payload: dict[str, Any] = {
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
        return payload, cfg.env, False, 1

    run_cli_action(ctx, "setup gateway-install", _run)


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
    "MOBILE_PLACEHOLDER",
    "OFFICIAL_DOCS_URL",
    "OFFICIAL_GATEWAY_DOWNLOAD_URL",
    "OFFICIAL_GUIDELINES_URL",
    "OFFICIAL_PORTAL_URL",
    "PROD_GATEWAY_DOMAIN",
    "TEST_GATEWAY_DOMAIN",
    "doctor_cmd",
    "register_setup_commands",
    "setup_app",
    "setup_gateway_config",
    "setup_gateway_install",
    "setup_gateway_start",
    "setup_keygen",
]
