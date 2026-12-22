"""CLI output envelope, Rich table rendering, secret redaction, and confirmation gate helpers."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.table import Table

from huasheng.client import HuashengClient
from huasheng.config import HuashengConfig
from huasheng.crypto import redact_secrets
from huasheng.errors import ConfirmationRequiredError, HuashengError, ValidationError


def to_jsonable(value: Any) -> Any:
    """Recursively convert Pydantic models, Paths, Decimals, etc. into JSON-safe primitives."""
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    return value


def resolve_output_format(fmt: str | None) -> Literal["json", "table"]:
    """Resolve output format: explicit flag, or table on TTY / json when non-TTY."""
    if fmt is None:
        return "table" if sys.stdout.isatty() else "json"
    cleaned = fmt.strip().lower()
    if cleaned in ("json", "table"):
        return cleaned  # type: ignore[return-value]
    raise ValidationError(
        f"Unsupported output format '{fmt}'",
        code="INVALID_FORMAT",
        hint="Use --format json or --format table",
    )


@dataclass
class CliContext:
    """Global CLI state shared across all Typer subcommands."""

    fmt: Literal["json", "table"]
    host: str | None = None
    http_port: int | None = None
    tcp_port: int | None = None
    timeout: float | None = None
    config_file: Path | None = None
    verbose: bool = False

    def load_config(self) -> HuashengConfig:
        overrides: dict[str, Any] = {}
        if self.host is not None:
            overrides["host"] = self.host
        if self.http_port is not None:
            overrides["http_port"] = self.http_port
        if self.tcp_port is not None:
            overrides["tcp_port"] = self.tcp_port
        if self.timeout is not None:
            overrides["timeout"] = self.timeout
        return HuashengConfig.load(
            config_file=self.config_file,
            overrides=overrides or None,
        )

    def create_client(self) -> HuashengClient:
        return HuashengClient(self.load_config())


def get_cli_context(ctx: typer.Context) -> CliContext:
    """Retrieve or initialize CliContext from Typer Context."""
    if isinstance(ctx.obj, CliContext):
        return ctx.obj
    return CliContext(fmt=resolve_output_format(None))


def _infer_count(data: Any) -> int:
    if data is None:
        return 0
    if isinstance(data, list):
        return len(data)
    return 1


def _render_table(data: Any, title: str) -> None:
    console = Console(file=sys.stdout)
    if isinstance(data, list):
        if not data:
            console.print(f"[dim]{title}: (empty)[/dim]")
            return
        if all(isinstance(row, dict) for row in data):
            cols: list[str] = []
            seen: set[str] = set()
            for row in data:
                for k in row:
                    sk = str(k)
                    if sk not in seen:
                        seen.add(sk)
                        cols.append(sk)
            table = Table(title=title, show_lines=False)
            for col in cols[:14]:
                table.add_column(col)
            for row in data:
                table.add_row(*[str(row.get(c, "")) for c in cols[:14]])
            console.print(table)
            return
        table = Table(title=title)
        table.add_column("value")
        for item in data:
            table.add_row(str(item))
        console.print(table)
        return

    if isinstance(data, dict):
        table = Table(title=title)
        table.add_column("field", style="bold")
        table.add_column("value")
        for k, v in data.items():
            rendered = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
            table.add_row(str(k), rendered)
        console.print(table)
        return

    console.print(str(data))


def emit_success(
    cli_ctx: CliContext,
    command: str,
    data: Any,
    *,
    env: str = "prod",
    dry_run: bool = False,
    count: int | None = None,
    warnings: list[str] | None = None,
    degraded: bool = False,
    missing_symbols: list[str] | None = None,
) -> None:
    """Write structured success output to stdout (JSON envelope or Rich table)."""
    safe_data = redact_secrets(to_jsonable(data))
    eff_count = _infer_count(safe_data) if count is None else count

    if cli_ctx.fmt == "json":
        meta: dict[str, Any] = {
            "command": command,
            "env": env,
            "dry_run": dry_run,
            "count": eff_count,
        }
        if degraded:
            meta["degraded"] = True
        if warnings:
            meta["warnings"] = list(warnings)
        if missing_symbols:
            meta["missing_symbols"] = list(missing_symbols)
        envelope = {
            "ok": True,
            "data": safe_data,
            "meta": meta,
        }
        sys.stdout.write(json.dumps(envelope, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    else:
        _render_table(safe_data, title=f"{command}{' (dry-run)' if dry_run else ''}")
        if warnings:
            err_console = Console(file=sys.stderr)
            for warning in warnings:
                err_console.print(f"[yellow]Warning:[/yellow] {warning}")


def detect_format_from_argv(argv: Sequence[str] | None = None) -> Literal["json", "table"]:
    """Detect output format from raw CLI argv before Click/Typer callback runs."""
    args = sys.argv[1:] if argv is None else list(argv)
    for idx, tok in enumerate(args):
        if tok.startswith("--format="):
            val = tok.split("=", 1)[1].strip().lower()
            if val in ("json", "table"):
                return val  # type: ignore[return-value]
        elif tok == "--format" and idx + 1 < len(args):
            val = args[idx + 1].strip().lower()
            if val in ("json", "table"):
                return val  # type: ignore[return-value]
    return "table" if sys.stdout.isatty() else "json"


def write_error_payload(fmt: Literal["json", "table"], err: HuashengError) -> None:
    """Write structured error payload to stderr without raising Exit."""
    payload = {"ok": False, "error": redact_secrets(to_jsonable(err.to_dict()))}

    if fmt == "json":
        sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stderr.flush()
    else:
        err_console = Console(file=sys.stderr)
        err_console.print(f"[red]Error ({err.error_type}/{err.subtype}):[/red] {err.message}")
        if err.hint:
            err_console.print(f"[yellow]Hint:[/yellow] {err.hint}")


def emit_error(cli_ctx: CliContext, err: HuashengError, *, command: str | None = None) -> None:
    """Write structured error payload to stderr and exit with `err.exit_code`."""
    if err.action is None and command is not None:
        err.action = command
    write_error_payload(cli_ctx.fmt, err)
    raise typer.Exit(code=err.exit_code)


def enforce_confirmation_gate(
    cli_ctx: CliContext,
    *,
    action: str,
    dry_run: bool,
    yes: bool,
    confirm: str | None,
) -> None:
    """Enforce exit-10 high-risk confirmation gate before ANY Gateway HTTP call."""
    if not dry_run and not yes and not (confirm and confirm.strip()):
        emit_error(
            cli_ctx,
            ConfirmationRequiredError(
                f"{action} requires confirmation",
                action=action,
            ),
            command=action,
        )


def run_cli_action(
    ctx: typer.Context,
    command: str,
    fn: Callable[[CliContext], tuple[Any, str, bool, int | None]],
) -> None:
    """Execute a CLI action and format success or HuashengError cleanly."""
    cli_ctx = get_cli_context(ctx)
    try:
        data, env, dry_run, count = fn(cli_ctx)
    except HuashengError as exc:
        emit_error(cli_ctx, exc, command=command)
        return
    emit_success(cli_ctx, command, data, env=env, dry_run=dry_run, count=count)


__all__ = [
    "CliContext",
    "detect_format_from_argv",
    "emit_error",
    "emit_success",
    "enforce_confirmation_gate",
    "get_cli_context",
    "resolve_output_format",
    "run_cli_action",
    "to_jsonable",
    "write_error_payload",
]
