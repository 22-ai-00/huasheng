"""Auth and config CLI commands (`huasheng auth ...`, `huasheng config ...`)."""

from __future__ import annotations

import sys
from typing import Any

import typer

from huasheng.cli.output import CliContext, run_cli_action
from huasheng.config import HuashengConfig, resolve_config_path, resolve_state_dir
from huasheng.constants import ExchangeType
from huasheng.errors import AuthError, GatewayError, UpstreamError, ValidationError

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
            if not health["http_reachable"]:
                return (
                    {
                        **health,
                        "logged_in": False,
                        "reason": "gateway_unreachable",
                    },
                    client.config.env,
                    False,
                    1,
                )
            try:
                client.account.query_margin_fund_info(ExchangeType.K)
                return (
                    {
                        **health,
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
) -> None:
    """Authenticate Gateway trade session (`POST /trade/TradeLogin`)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        cfg = cli_ctx.load_config()
        if pin_stdin:
            pin = sys.stdin.read().strip()
            if not pin:
                raise ValidationError(
                    "No trade PIN received on stdin",
                    code="MISSING_TRADE_PIN",
                    hint=(
                        "Pipe PIN via stdin, e.g. "
                        'printf \'%s\\n\' "$HUASHENG_TRADE_PIN" | huasheng auth login --pin-stdin'
                    ),
                )
        elif cfg.trade_pin:
            pin = cfg.trade_pin
        elif sys.stdin.isatty():
            pin = typer.prompt("Trade PIN", hide_input=True)
            if not pin:
                raise ValidationError("Trade PIN cannot be empty", code="EMPTY_PIN")
        else:
            raise ValidationError(
                "Trade PIN is required for auth login",
                code="MISSING_TRADE_PIN",
                hint="Use --pin-stdin or set HUASHENG_TRADE_PIN",
            )

        with cli_ctx.create_client() as client:
            res = client.session.trade_login(pin)
            return (
                {
                    "logged_in": res.success,
                    "env": client.config.env,
                    "host": client.config.host,
                    "http_port": client.config.http_port,
                },
                client.config.env,
                False,
                1,
            )

    run_cli_action(ctx, "auth login", _run)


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
    if key in ("verify_push_signature", "auto_subscribe"):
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
