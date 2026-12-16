"""Auth and config CLI commands (`huasheng auth ...`, `huasheng config ...`)."""

from __future__ import annotations

import sys
from typing import Any

import typer

from huasheng.cli.output import CliContext, run_cli_action
from huasheng.config import HuashengConfig, resolve_config_path, resolve_state_dir
from huasheng.constants import ExchangeType, Routes
from huasheng.errors import AuthError, GatewayError, UpstreamError, ValidationError
from huasheng.pin_store import (
    clear_trade_pin,
    has_saved_trade_pin,
    resolve_runtime_trade_pin,
    save_trade_pin,
)

auth_app = typer.Typer(name="auth", help="Manage Gateway trade login session and health.")
config_app = typer.Typer(name="config", help="Manage local Huasheng CLI configuration.")

_SETTABLE_CONFIG_KEYS = frozenset(
    {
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
    }
)


@auth_app.command("check")
def auth_check(ctx: typer.Context) -> None:
    """Check Gateway HTTP and TCP port reachability."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            res = client.health_check()
            return res, client.config.env, False, 1

    run_cli_action(ctx, "auth check", _run)


@auth_app.command("status")
def auth_status(ctx: typer.Context) -> None:
    """Check Gateway reachability and current TradeLogin session status."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            health = client.health_check()
            pin_saved, pin_source = has_saved_trade_pin(state_dir=client.config.state_dir)
            pin_meta = {
                "pin_saved": pin_saved,
                "pin_source": pin_source or ("env" if client.config.trade_pin else None),
                "auto_trade_login": client.config.auto_trade_login,
            }
            if not health["http_reachable"]:
                return (
                    {
                        **health,
                        **pin_meta,
                        "logged_in": False,
                        "reason": "gateway_unreachable",
                    },
                    client.config.env,
                    False,
                    1,
                )
            try:
                client.transport.post(
                    Routes.TRADE_QUERY_MARGIN_FUND_INFO,
                    {"exchangeType": ExchangeType.K.value},
                    allow_auto_login=False,
                )
                return (
                    {
                        **health,
                        **pin_meta,
                        "logged_in": True,
                    },
                    client.config.env,
                    False,
                    1,
                )
            except AuthError as exc:
                return (
                    {
                        **health,
                        **pin_meta,
                        "logged_in": False,
                        "code": exc.code,
                        "reason": exc.subtype,
                        "message": exc.message,
                    },
                    client.config.env,
                    False,
                    1,
                )
            except (GatewayError, UpstreamError) as exc:
                return (
                    {
                        **health,
                        **pin_meta,
                        "logged_in": False,
                        "reason": exc.subtype,
                        "message": exc.message,
                    },
                    client.config.env,
                    False,
                    1,
                )

    run_cli_action(ctx, "auth status", _run)


@auth_app.command("login")
def auth_login(
    ctx: typer.Context,
    pin_stdin: bool = typer.Option(
        False,
        "--pin-stdin",
        help="Read trade PIN securely from stdin.",
    ),
    save: bool = typer.Option(
        False,
        "--save",
        help="Also save the verified Trade PIN encrypted locally for automatic relogin.",
    ),
    backend: str = typer.Option(
        "auto",
        "--backend",
        help="PIN store backend when --save is set: auto, encrypted_file, or keyring.",
    ),
) -> None:
    """Authenticate Gateway trade session (`POST /trade/TradeLogin`)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        pin_source: str | None = None
        if pin_stdin:
            pin = sys.stdin.read().strip()
            pin_source = "stdin"
            if not pin:
                raise ValidationError(
                    "No trade PIN received on stdin",
                    code="MISSING_TRADE_PIN",
                    hint=(
                        "Pipe PIN via stdin, e.g. "
                        'printf \'%s\\n\' "$HUASHENG_TRADE_PIN" | huasheng auth login --pin-stdin'
                    ),
                )
        else:
            runtime_pin, runtime_src = resolve_runtime_trade_pin(cfg)
            if runtime_pin:
                pin = runtime_pin
                pin_source = runtime_src
            elif sys.stdin.isatty():
                pin = str(typer.prompt("Trade PIN", hide_input=True, err=True)).strip()
                pin_source = "prompt"
                if not pin:
                    raise ValidationError("Trade PIN cannot be empty", code="EMPTY_PIN")
            else:
                raise ValidationError(
                    "Trade PIN is required for auth login",
                    code="MISSING_TRADE_PIN",
                    hint="Use --pin-stdin, `huasheng auth save-pin`, or set HUASHENG_TRADE_PIN",
                )

        with cli_ctx.create_client() as client:
            res = client.session.trade_login(pin)
            saved_info: dict[str, Any] | None = None
            if save and res.success:
                saved_info = save_trade_pin(pin, state_dir=cfg.state_dir, backend=backend)
            pin_saved_flag, _ = has_saved_trade_pin(state_dir=cfg.state_dir)
            return (
                {
                    "logged_in": res.success,
                    "pin_source": pin_source,
                    "pin_saved": bool(saved_info["saved"]) if saved_info else pin_saved_flag,
                    "env": client.config.env,
                    "host": client.config.host,
                    "http_port": client.config.http_port,
                },
                client.config.env,
                False,
                1,
            )

    run_cli_action(ctx, "auth login", _run)


@auth_app.command("save-pin")
def auth_save_pin(
    ctx: typer.Context,
    pin_stdin: bool = typer.Option(
        False,
        "--pin-stdin",
        help="Read trade PIN securely from stdin.",
    ),
    backend: str = typer.Option(
        "auto",
        "--backend",
        help="Storage backend: auto (OS keyring if available, else AES-256-GCM 0600 file), "
        "encrypted_file, or keyring.",
    ),
    verify: bool = typer.Option(
        True,
        "--verify/--no-verify",
        help="Verify PIN against running Gateway (`TradeLogin`) before saving.",
    ),
) -> None:
    """Encrypt and store Trade PIN locally for automatic silent relogin on read-only queries."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        if pin_stdin:
            pin = sys.stdin.read().strip()
            if not pin:
                raise ValidationError(
                    "No trade PIN received on stdin",
                    code="MISSING_TRADE_PIN",
                    hint="Pipe PIN via stdin to `huasheng auth save-pin --pin-stdin`.",
                )
        elif sys.stdin.isatty():
            pin = str(
                typer.prompt(
                    "Trade PIN (will be encrypted locally)",
                    default="",
                    show_default=False,
                    hide_input=True,
                    err=True,
                )
            ).strip()
            if not pin:
                raise ValidationError("Trade PIN cannot be empty", code="EMPTY_PIN")
        else:
            raise ValidationError(
                "Interactive terminal or --pin-stdin is required for `auth save-pin`",
                code="MISSING_TRADE_PIN",
                hint="Run `huasheng auth save-pin` in your own terminal (or use --pin-stdin).",
            )

        logged_in = False
        if verify:
            with cli_ctx.create_client() as client:
                health = client.health_check()
                if not health["http_reachable"]:
                    raise GatewayError(
                        "Gateway is not reachable; cannot verify Trade PIN before saving",
                        code="GATEWAY_UNREACHABLE",
                        hint="Start Gateway first (`huasheng gateway start -d`) or pass "
                        "`--no-verify` to save offline.",
                    )
                res = client.session.trade_login(pin)
                logged_in = res.success

        saved_info = save_trade_pin(pin, state_dir=cfg.state_dir, backend=backend)
        return (
            {
                "saved": saved_info["saved"],
                "backend": saved_info["backend"],
                "path": saved_info["path"],
                "verified": verify,
                "logged_in": logged_in,
                "auto_trade_login": cfg.auto_trade_login,
            },
            cfg.env,
            False,
            1,
        )

    run_cli_action(ctx, "auth save-pin", _run)


@auth_app.command("clear-pin")
def auth_clear_pin(ctx: typer.Context) -> None:
    """Delete locally saved encrypted Trade PIN (file and/or OS keyring)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        res = clear_trade_pin(state_dir=cfg.state_dir)
        return res, cfg.env, False, 1

    run_cli_action(ctx, "auth clear-pin", _run)


@auth_app.command("logout")
def auth_logout(ctx: typer.Context) -> None:
    """Terminate active Gateway trade session (`POST /trade/TradeLogout`)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            res = client.session.trade_logout()
            return {"logged_out": res.success}, client.config.env, False, 1

    run_cli_action(ctx, "auth logout", _run)


@config_app.command("path")
def config_path(ctx: typer.Context) -> None:
    """Show resolved config.toml and state directory paths."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg_file = resolve_config_path(cli_ctx.config_file)
        state_dir = resolve_state_dir()
        env = "prod"
        if cfg_file.exists():
            env = cli_ctx.load_config().env
        return (
            {
                "config_file": str(cfg_file),
                "state_dir": str(state_dir),
                "exists": cfg_file.exists(),
            },
            env,
            False,
            1,
        )

    run_cli_action(ctx, "config path", _run)


@config_app.command("show")
def config_show(ctx: typer.Context) -> None:
    """Display effective configuration with all secrets redacted."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        return cfg.to_redacted_dict(), cfg.env, False, 1

    run_cli_action(ctx, "config show", _run)


@config_app.command("init")
def config_init(
    ctx: typer.Context,
    host: str | None = typer.Option(None, "--host", help="Gateway host."),
    http_port: int | None = typer.Option(None, "--http-port", help="Gateway HTTP port."),
    tcp_port: int | None = typer.Option(None, "--tcp-port", help="Gateway TCP push port."),
    env: str | None = typer.Option(None, "--env", help="Environment: prod or test."),
) -> None:
    """Initialize or update config.toml with secure 0700/0600 permissions."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        overrides: dict[str, Any] = {}
        if host is not None:
            overrides["host"] = host
        elif cli_ctx.host is not None:
            overrides["host"] = cli_ctx.host
        if http_port is not None:
            overrides["http_port"] = http_port
        elif cli_ctx.http_port is not None:
            overrides["http_port"] = cli_ctx.http_port
        if tcp_port is not None:
            overrides["tcp_port"] = tcp_port
        elif cli_ctx.tcp_port is not None:
            overrides["tcp_port"] = cli_ctx.tcp_port
        if env is not None:
            overrides["env"] = env.strip().lower()
        if cli_ctx.timeout is not None:
            overrides["timeout"] = cli_ctx.timeout

        cfg = HuashengConfig.load(
            config_file=cli_ctx.config_file,
            overrides=overrides or None,
        )
        saved_path = cfg.save()
        return (
            {
                "saved": str(saved_path),
                "config": cfg.to_redacted_dict(),
            },
            cfg.env,
            False,
            1,
        )

    run_cli_action(ctx, "config init", _run)


def _coerce_config_value(key: str, raw_val: str) -> Any:
    if key in ("http_port", "tcp_port", "read_retries"):
        try:
            return int(raw_val)
        except ValueError as exc:
            raise ValidationError(
                f"Key '{key}' requires an integer value", code="INVALID_VALUE"
            ) from exc
    if key in ("timeout", "max_price_deviation_pct"):
        try:
            return float(raw_val)
        except ValueError as exc:
            raise ValidationError(
                f"Key '{key}' requires a numeric value", code="INVALID_VALUE"
            ) from exc
    if key in ("verify_push_signature", "auto_subscribe", "auto_trade_login"):
        lowered = raw_val.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise ValidationError(f"Key '{key}' requires true or false", code="INVALID_VALUE")
    if key == "env":
        return raw_val.strip().lower()
    return raw_val


@config_app.command("set")
def config_set(
    ctx: typer.Context,
    key: str = typer.Argument(..., help="Configuration key name."),
    value: str = typer.Argument(..., help="Configuration value."),
) -> None:
    """Update a single setting in config.toml."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cleaned_key = key.strip()
        if cleaned_key in ("trade_pin", "pin", "password"):
            raise ValidationError(
                f"Secret key '{cleaned_key}' cannot be persisted to config.toml",
                code="SECRET_NOT_PERSISTABLE",
                hint="Use HUASHENG_TRADE_PIN env var or `huasheng auth login --pin-stdin`",
            )
        if cleaned_key not in _SETTABLE_CONFIG_KEYS:
            raise ValidationError(
                f"Unknown or unsupported config key '{cleaned_key}'",
                code="INVALID_CONFIG_KEY",
                hint=f"Allowed keys: {', '.join(sorted(_SETTABLE_CONFIG_KEYS))}",
            )
        coerced = _coerce_config_value(cleaned_key, value)
        cfg = HuashengConfig.load(
            config_file=cli_ctx.config_file,
            overrides={cleaned_key: coerced},
        )
        saved_path = cfg.save()
        return (
            {
                "saved": str(saved_path),
                "updated": {cleaned_key: cfg.to_redacted_dict().get(cleaned_key)},
                "config": cfg.to_redacted_dict(),
            },
            cfg.env,
            False,
            1,
        )

    run_cli_action(ctx, "config set", _run)


__all__ = ["auth_app", "config_app"]
