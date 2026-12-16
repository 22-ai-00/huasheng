"""Root Typer CLI application for `huasheng` / `hstong`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Literal

import typer

try:
    from typer._click.exceptions import ClickException, UsageError
except ImportError:  # pragma: no cover
    from click.exceptions import ClickException, UsageError  # type: ignore[import-not-found,no-redef]

from huasheng import __version__
from huasheng.cli.account_cmd import register_account_commands
from huasheng.cli.algo_cmd import algo_app
from huasheng.cli.auth_cmd import auth_app, config_app
from huasheng.cli.futures_cmd import futures_app
from huasheng.cli.gateway_cmd import gateway_app
from huasheng.cli.market_cmd import register_market_commands
from huasheng.cli.onboard_cmd import register_onboard_command
from huasheng.cli.output import (
    CliContext,
    detect_format_from_argv,
    emit_error,
    enforce_confirmation_gate,
    resolve_output_format,
    run_cli_action,
    write_error_payload,
)
from huasheng.cli.setup_cmd import register_setup_commands
from huasheng.cli.stream_cmd import stream_app
from huasheng.cli.trade_cmd import order_app
from huasheng.constants import ALL_ROUTES
from huasheng.errors import HuashengError, ValidationError
from huasheng.transport import is_mutation_route, normalize_route

app = typer.Typer(
    name="huasheng",
    help="Huasheng (华盛通) OpenAPI CLI for market data, portfolio, streaming, and safe trading.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"huasheng {__version__}")
        raise typer.Exit(0)


@app.callback()
def root_callback(
    ctx: typer.Context,
    fmt: str | None = typer.Option(
        None,
        "--format",
        help="Output format: json or table (defaults to json when non-TTY, table on TTY).",
    ),
    host: str | None = typer.Option(None, "--host", help="Override Gateway host."),
    port: int | None = typer.Option(None, "--port", help="Override Gateway HTTP port."),
    tcp_port: int | None = typer.Option(None, "--tcp-port", help="Override Gateway TCP push port."),
    timeout: float | None = typer.Option(
        None, "--timeout", help="Override HTTP timeout (seconds)."
    ),
    config: Path | None = typer.Option(None, "--config", help="Path to config.toml."),
    verbose: bool = typer.Option(False, "--verbose", help="Enable verbose diagnostic metadata."),
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show huasheng CLI version and exit.",
    ),
) -> None:
    """Configure global CLI options for all subcommands."""
    try:
        resolved_fmt = resolve_output_format(fmt)
    except HuashengError as exc:
        fallback_fmt: Literal["json", "table"] = "table" if sys.stdout.isatty() else "json"
        emit_error(CliContext(fmt=fallback_fmt), exc, command="huasheng")
        return

    ctx.obj = CliContext(
        fmt=resolved_fmt,
        host=host,
        http_port=port,
        tcp_port=tcp_port,
        timeout=timeout,
        config_file=config,
        verbose=verbose,
    )


@app.command("raw")
def raw_cmd(
    ctx: typer.Context,
    route: str = typer.Argument(..., help="Official Gateway route (e.g. /hs/rate/queryList)."),
    params_json: str = typer.Option(
        "{}",
        "--params-json",
        help="JSON object string of route parameters.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm execution for mutating routes."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Invoke any of the 54 official Gateway HTTP routes directly."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        norm_route = normalize_route(route)
        if norm_route not in ALL_ROUTES:
            raise ValidationError(
                f"Unknown Huasheng Gateway route '{route}'",
                code="UNKNOWN_ROUTE",
                hint=(
                    "Inspect `huasheng raw --help` or docs/API_COVERAGE.md "
                    "for the 54 supported routes"
                ),
                details={"route": norm_route},
            )

        try:
            parsed_params = json.loads(params_json)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid JSON passed to --params-json: {exc}",
                code="INVALID_JSON",
            ) from exc
        if not isinstance(parsed_params, dict):
            raise ValidationError(
                "--params-json must decode to a JSON object",
                code="INVALID_JSON",
            )

        mutating = is_mutation_route(norm_route)
        if mutating:
            enforce_confirmation_gate(
                cli_ctx,
                action=f"raw {norm_route}",
                dry_run=dry_run,
                yes=yes,
                confirm=confirm,
            )

        confirm_payload = {"route": norm_route, "params": parsed_params}
        with cli_ctx.create_client() as client:
            if dry_run:
                if mutating:
                    preview = client.trading_service.preview_mutation("raw", confirm_payload)
                    return preview.model_dump(mode="json"), client.config.env, True, 1
                return (
                    {
                        "dry_run": True,
                        "mutation": False,
                        "route": norm_route,
                        "params": parsed_params,
                    },
                    client.config.env,
                    True,
                    1,
                )

            if mutating and confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "raw", confirm_payload)

            data = client.transport.post(norm_route, parsed_params)
            return data, client.config.env, False, (len(data) if isinstance(data, list) else 1)

    run_cli_action(ctx, "raw", _run)


app.add_typer(auth_app, name="auth")
app.add_typer(config_app, name="config")
app.add_typer(gateway_app, name="gateway")
register_setup_commands(app)
register_onboard_command(app)
register_market_commands(app)
register_account_commands(app)
app.add_typer(order_app, name="order")
app.add_typer(algo_app, name="algo")
app.add_typer(futures_app, name="futures")
app.add_typer(stream_app, name="stream")


def main() -> None:
    """Console script entrypoint for `huasheng` and `hstong`."""
    try:
        exit_code = app(standalone_mode=False)
    except typer.Exit as exc:
        raise SystemExit(exc.exit_code) from None
    except UsageError as exc:
        fmt = detect_format_from_argv()
        if fmt == "json":
            err = ValidationError(
                exc.format_message(),
                subtype="usage_error",
                code="USAGE_ERROR",
                hint="Run with --help to inspect valid options and arguments",
                exit_code=exc.exit_code,
            )
            write_error_payload("json", err)
        else:
            exc.show()
        raise SystemExit(exc.exit_code) from None
    except typer.Abort:
        fmt = detect_format_from_argv()
        if fmt == "json":
            err = ValidationError(
                "Command aborted",
                subtype="aborted",
                code="ABORTED",
                exit_code=1,
            )
            write_error_payload("json", err)
        raise SystemExit(1) from None
    except ClickException as exc:
        fmt = detect_format_from_argv()
        if fmt == "json":
            err = ValidationError(
                exc.format_message(),
                subtype="cli_error",
                code="CLI_ERROR",
                exit_code=exc.exit_code,
            )
            write_error_payload("json", err)
        else:
            exc.show()
        raise SystemExit(exc.exit_code) from None
    except HuashengError as exc:
        fmt = detect_format_from_argv()
        write_error_payload(fmt, exc)
        raise SystemExit(exc.exit_code) from None
    if isinstance(exit_code, int) and exit_code != 0:
        raise SystemExit(exit_code)


__all__ = ["app", "main"]
