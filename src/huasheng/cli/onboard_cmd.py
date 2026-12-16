"""Foolproof interactive onboarding wizard (`huasheng onboard`)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.panel import Panel

from huasheng.cli.gateway_cmd import DEFAULT_TMUX_SESSION, start_gateway_background
from huasheng.cli.output import CliContext, emit_error, get_cli_context, run_cli_action
from huasheng.cli.setup_cmd import (
    IP_WHITELIST_HINT,
    OFFICIAL_PORTAL_URL,
    _gateway_binary_name,
    _gateway_dir,
    _has_mobile_placeholder,
    _normalize_platform,
    _read_gateway_xml_fields,
    detect_public_ip,
    ensure_keypair,
    install_gateway_binary,
    run_bootstrap,
    write_gateway_config_file,
)
from huasheng.config import resolve_config_path
from huasheng.constants import ExchangeType, Routes
from huasheng.errors import AuthError, GatewayError, HuashengError, UpstreamError
from huasheng.pin_store import has_saved_trade_pin, save_trade_pin


def _check_ready_state(cli_ctx: CliContext) -> tuple[bool, bool, bool]:
    """Return (http_reachable, tcp_reachable, logged_in)."""
    with cli_ctx.create_client() as client:
        health = client.health_check()
        logged_in = False
        if health["http_reachable"]:
            try:
                client.transport.post(
                    Routes.TRADE_QUERY_MARGIN_FUND_INFO,
                    {"exchangeType": ExchangeType.K.value},
                    allow_auto_login=False,
                )
                logged_in = True
            except (AuthError, GatewayError, UpstreamError):
                logged_in = False
        return bool(health["http_reachable"]), bool(health["tcp_reachable"]), logged_in


def onboard_cmd(
    ctx: typer.Context,
    resume: bool = typer.Option(
        True,
        "--resume/--restart",
        help="Skip already-completed steps automatically (default: --resume).",
    ),
    country_code: str | None = typer.Option(
        None,
        "--country-code",
        help="Override login mobile country code (e.g. CHN, HKG).",
    ),
    trade_source: str | None = typer.Option(
        None,
        "--trade-source",
        help="Override trade route source: HKG (international/HK) or CHN (mainland).",
    ),
    env: str = typer.Option(
        "prod",
        "--env",
        help="Gateway environment: prod or test.",
    ),
    install_dir: Path | None = typer.Option(
        None,
        "--dir",
        help="Target directory for HSOpenAPIGateway installation.",
    ),
    archive: Path | None = typer.Option(
        None,
        "--archive",
        help="Use a local HSOpenAPIGateway archive file instead of downloading.",
    ),
    detect_ip: bool = typer.Option(
        True,
        "--detect-ip/--no-detect-ip",
        help="Auto-detect public egress IPv4 for Developer Portal IP whitelist.",
    ),
    non_interactive: bool = typer.Option(
        False,
        "--non-interactive",
        help="Run non-interactive bootstrap and output structured JSON (for AI/scripts).",
    ),
) -> None:
    """Guided one-command setup wizard: keys, IP whitelist, Gateway install, SMS bind, and login."""
    if non_interactive:

        def _run_bootstrap(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            payload, resolved_env = run_bootstrap(
                cli_ctx,
                country_code=country_code or "CHN",
                trade_source=trade_source or "HKG",
                env=env,
                install_dir=install_dir,
                archive=archive,
                detect_ip=detect_ip,
                force_config=not resume,
            )
            return payload, resolved_env, False, 1

        run_cli_action(ctx, "onboard", _run_bootstrap)
        return

    cli_ctx = get_cli_context(ctx)
    console = Console()
    cfg_path = resolve_config_path(cli_ctx.config_file)
    keys_dir = cfg_path.parent / "keys"
    gw_cfg_path = cfg_path.parent / "gateway-config.xml"

    try:
        http_up, tcp_up, logged_in = _check_ready_state(cli_ctx)
        if resume and http_up and logged_in:
            console.print(
                Panel.fit(
                    "[bold green]Huasheng OpenAPI is already ready![/bold green]\n"
                    "Try: [cyan]huasheng quote 00700.HK[/cyan] or "
                    "[cyan]huasheng portfolio --market all --base HKD[/cyan]",
                    title="huasheng onboard",
                )
            )
            return

        # Step 1/5: RSA Keypair & Public Egress IP
        console.rule("[bold cyan]Step 1 / 5 — RSA Keys & Developer Portal[/bold cyan]")
        key_info = ensure_keypair(keys_dir, force=False)
        public_ip = detect_public_ip() if detect_ip else None
        if key_info["created"]:
            console.print(
                f"[green]Generated RSA-1024 PKCS#8 keypair:[/green] {key_info['public_key_path']}"
            )
        else:
            console.print(
                f"[green]Reusing existing RSA keypair:[/green] {key_info['public_key_path']}"
            )

        if not http_up:
            ip_line = (
                f"[bold yellow]{public_ip}[/bold yellow]"
                if public_ip
                else "[dim](auto-detect unavailable; check https://ifconfig.me)[/dim]"
            )
            console.print(
                Panel(
                    f"[bold]Developer Portal:[/bold] {OFFICIAL_PORTAL_URL}\n"
                    f"[bold]Public Egress IP (IP Whitelist):[/bold] {ip_line}\n"
                    f"[dim]{IP_WHITELIST_HINT}[/dim]\n\n"
                    f"[bold]Public Key (PEM):[/bold]\n{key_info['public_key_pem'].strip()}\n\n"
                    f"[bold]Public Key (Single-line Base64):[/bold]\n"
                    f"{key_info['public_key_base64']}",
                    title="Paste into Huasheng Developer Portal",
                )
            )
            if not typer.confirm(
                "Have you uploaded the public key & IP whitelist in the Developer Portal?",
                default=True,
            ):
                console.print(
                    "[yellow]Paused.[/yellow] Run [cyan]huasheng onboard[/cyan] again once ready."
                )
                return

        # Step 2/5: Gateway Config (countryCode / tradeSource / hidden mobile)
        console.rule("[bold cyan]Step 2 / 5 — Gateway Configuration[/bold cyan]")
        existing_fields = _read_gateway_xml_fields(gw_cfg_path) if gw_cfg_path.is_file() else {}
        has_real_mobile = gw_cfg_path.is_file() and not _has_mobile_placeholder(gw_cfg_path)

        keep_existing = False
        if resume and has_real_mobile and country_code is None and trade_source is None:
            keep_existing = typer.confirm(
                f"Existing gateway-config.xml already has mobile configured "
                f"(countryCode={existing_fields.get('countryCode', 'CHN')}, "
                f"tradeSource={existing_fields.get('tradeSource', 'HKG')}). Keep it?",
                default=True,
            )

        if not keep_existing:
            cc_default = country_code or existing_fields.get("countryCode") or "CHN"
            ts_default = (trade_source or existing_fields.get("tradeSource") or "HKG").upper()
            chosen_cc = (
                country_code
                if country_code is not None
                else str(
                    typer.prompt(
                        "Login mobile country code (CHN=+86, HKG=+852)",
                        default=cc_default,
                    )
                ).strip()
            )
            chosen_ts = (
                trade_source
                if trade_source is not None
                else str(
                    typer.prompt(
                        "Trade route source (HKG=International/HK, CHN=Mainland)",
                        default=ts_default,
                    )
                )
                .strip()
                .upper()
            )
            chosen_remember = typer.confirm(
                "Enable rememberPassword=1 (skip SMS on future restarts after first bind)?",
                default=True,
            )
            use_prompt_mobile = not has_real_mobile or typer.confirm(
                "Re-enter Huasheng login mobile number?",
                default=False,
            )
            write_gateway_config_file(
                cli_ctx,
                output=gw_cfg_path,
                private_key=Path(key_info["private_key_path"]),
                mobile_prompt=use_prompt_mobile,
                country_code=chosen_cc,
                trade_source=chosen_ts,
                env=env,
                remember_password=chosen_remember,
                sync_cli_config=True,
                force=gw_cfg_path.exists(),
            )
            console.print(f"[green]Saved gateway config:[/green] {gw_cfg_path}")

        # Step 3/5: Auto-Download & Install Gateway
        console.rule("[bold cyan]Step 3 / 5 — Download & Install HSOpenAPIGateway[/bold cyan]")
        inst = install_gateway_binary(
            cfg_path,
            install_dir=install_dir,
            archive=archive,
            url=None,
            force=False,
        )
        if inst["already_installed"]:
            console.print(
                f"[green]HSOpenAPIGateway already installed:[/green] {inst['binary_path']}"
            )
        else:
            console.print(f"[green]Installed HSOpenAPIGateway:[/green] {inst['binary_path']}")

        if inst["manual_install_required"]:
            console.print(
                f"[yellow]macOS GUI installer saved to:[/yellow] {inst['binary_path']}\n"
                "Please open the .dmg, install & start HSOpenAPIGateway GUI, and press Enter."
            )
            typer.confirm("Is HSOpenAPIGateway GUI now running?", default=True)

        # Step 4/5: Start Gateway & SMS Device Binding
        console.rule("[bold cyan]Step 4 / 5 — Start Local Gateway[/bold cyan]")
        http_up, tcp_up, logged_in = _check_ready_state(cli_ctx)
        if http_up:
            console.print("[green]Gateway HTTP port is already reachable![/green]")
        else:
            plat = _normalize_platform(sys.platform)
            target_dir = (
                install_dir.expanduser() if install_dir is not None else _gateway_dir(cfg_path)
            )
            binary_path = target_dir / _gateway_binary_name(plat)
            latest_fields = _read_gateway_xml_fields(gw_cfg_path)
            password_cached = bool(latest_fields.get("rememberPasswordCache"))

            if password_cached and plat != "darwin":
                console.print("Detected cached gateway login; starting Gateway in background...")
                bg_payload, _ = start_gateway_background(
                    cli_ctx,
                    install_dir=install_dir,
                    backend="auto",
                    session_name=DEFAULT_TMUX_SESSION,
                    wait=15.0,
                )
                http_up = bool(bg_payload["http_reachable"])

            if not http_up and plat != "darwin":
                if plat != "win32" and shutil.which("tmux"):
                    start_gateway_background(
                        cli_ctx,
                        install_dir=install_dir,
                        backend="tmux",
                        session_name=DEFAULT_TMUX_SESSION,
                        wait=1.0,
                    )
                    console.print(
                        Panel(
                            "Attaching to HSOpenAPIGateway console in [bold]tmux[/bold].\n"
                            "1. Enter your Huasheng login password & SMS verification code.\n"
                            "2. Once you see [green]HTTP 请求地址 http://127.0.0.1:11111[/green],\n"
                            "   press [bold yellow]Ctrl-b[/bold yellow] then "
                            "[bold yellow]d[/bold yellow] to detach and return to this wizard.",
                            title="Interactive Device Binding",
                        )
                    )
                    subprocess.call(["tmux", "attach-session", "-t", DEFAULT_TMUX_SESSION])
                else:
                    console.print(
                        f"Please run [cyan]huasheng gateway start[/cyan] (or `{binary_path}`) "
                        "in another terminal window, complete SMS device binding, then press Enter."
                    )
                    typer.confirm("Is HSOpenAPIGateway now running?", default=True)

            http_up, tcp_up, logged_in = _check_ready_state(cli_ctx)
            if not http_up:
                console.print(
                    "[yellow]Gateway HTTP port is not reachable yet.[/yellow] "
                    "Once Gateway is running, re-run [cyan]huasheng onboard[/cyan]."
                )
                return

        # Step 5/5: Trade PIN Login & Final Verification
        console.rule("[bold cyan]Step 5 / 5 — TradeLogin & Verification[/bold cyan]")
        if not logged_in:
            with cli_ctx.create_client() as client:
                for attempt in range(1, 4):
                    pin = str(
                        typer.prompt(
                            "Enter 6-digit Trade PIN (hidden)",
                            default="",
                            show_default=False,
                            hide_input=True,
                        )
                    ).strip()
                    if not pin:
                        console.print("[red]Trade PIN cannot be empty.[/red]")
                        continue
                    try:
                        client.session.trade_login(pin)
                        logged_in = True
                        already_saved, _ = has_saved_trade_pin(state_dir=client.config.state_dir)
                        if not already_saved and typer.confirm(
                            "Save Trade PIN encrypted locally for automatic silent relogin?",
                            default=False,
                        ):
                            saved = save_trade_pin(pin, state_dir=client.config.state_dir)
                            console.print(
                                f"[green]Saved encrypted Trade PIN ({saved['backend']}).[/green]"
                            )
                        break
                    except HuashengError as exc:
                        console.print(
                            f"[red]TradeLogin failed (attempt {attempt}/3):[/red] {exc.message}"
                        )

        http_up, tcp_up, logged_in = _check_ready_state(cli_ctx)
        if http_up and logged_in:
            console.print(
                Panel.fit(
                    "[bold green]All set! Huasheng OpenAPI is ready.[/bold green]\n\n"
                    "Try:\n"
                    "  [cyan]huasheng quote 00700.HK AAPL.US[/cyan]\n"
                    "  [cyan]huasheng portfolio --market all --base HKD[/cyan]\n"
                    "  [cyan]huasheng gateway status[/cyan]\n\n"
                    "[dim]Tip: After a reboot, run `huasheng gateway start -d` + "
                    "`huasheng auth login`.[/dim]",
                    title="Onboarding Complete",
                )
            )
        else:
            console.print(
                "[yellow]TradeLogin is still pending.[/yellow] "
                "Run [cyan]huasheng auth login[/cyan] "
                "and verify with [cyan]huasheng doctor[/cyan]."
            )
    except typer.Abort:
        console.print(
            "\n[yellow]Onboarding paused.[/yellow] "
            "Run [cyan]huasheng onboard[/cyan] to resume."
        )
    except HuashengError as exc:
        emit_error(cli_ctx, exc, command="onboard")


def register_onboard_command(root_app: typer.Typer) -> None:
    """Register `huasheng onboard` on the root CLI app."""
    root_app.command("onboard")(onboard_cmd)


__all__ = ["onboard_cmd", "register_onboard_command"]
