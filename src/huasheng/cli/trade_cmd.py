"""Stock & option order query and execution CLI commands (`huasheng order ...`)."""

from __future__ import annotations

from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from huasheng.cli.output import (
    CliContext,
    emit_error,
    enforce_confirmation_gate,
    get_cli_context,
    run_cli_action,
)
from huasheng.constants import EntrustBs, EntrustType
from huasheng.errors import HuashengError, ValidationError
from huasheng.services.order_rules import (
    CONDITIONAL_ENTRUST_TYPES,
    list_order_types,
    normalize_entrust_type,
)
from huasheng.services.portfolio import normalize_markets
from huasheng.symbols import market_to_exchange_type, parse_symbol

order_app = typer.Typer(
    name="order",
    help="Query, place, modify, and cancel regular and conditional stock/option orders.",
)


@order_app.command("types")
def order_types(
    ctx: typer.Context,
    market: str = typer.Option("all", "--market", help="Market filter: HK|US|SH|SZ|all."),
    kind: str = typer.Option("all", "--kind", help="Category filter: all|regular|conditional."),
) -> None:
    """List supported Huasheng OpenAPI order types and parameter constraints (offline)."""
    cli_ctx = get_cli_context(ctx)
    if cli_ctx.fmt == "table":
        try:
            items = list_order_types(market=market, kind=kind)
        except HuashengError as exc:
            emit_error(cli_ctx, exc, command="order types")
            return
        table = Table(title="Huasheng Order Types")
        table.add_column("code", style="bold")
        table.add_column("alias")
        table.add_column("name")
        table.add_column("kind")
        table.add_column("markets")
        table.add_column("sessions")
        table.add_column("price")
        table.add_column("extra")
        for item in items:
            sessions = "; ".join(
                f"{mkt}:{','.join(sess)}" for mkt, sess in item["sessions_by_market"].items()
            )
            extras: list[str] = []
            if item["requires_iceberg_size"]:
                extras.append("iceberg_size")
            if item["requires_cond_track"]:
                extras.append("track:1|2")
            if item["valid_days_range"]:
                extras.append(f"days:1-{item['valid_days_range'][1]}")
            if item["legacy_warning"]:
                extras.append("compat")
            table.add_row(
                str(item["code"]),
                str(item["canonical_alias"]),
                str(item["name_zh"]),
                str(item["category"]),
                ",".join(item["markets"]) + ("+opt" if item["supports_us_options"] else ""),
                sessions,
                "omit" if item["is_market_price"] else "req",
                ",".join(extras) or "-",
            )
        Console().print(table)
        return

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        items = list_order_types(market=market, kind=kind)
        return items, "local", False, len(items)

    run_cli_action(ctx, "order types", _run)


@order_app.command("list")
def order_list(
    ctx: typer.Context,
    market: str = typer.Option("all", "--market", help="Market filter: HK|US|SH|SZ|all."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
    cursor: str = typer.Option("0", "--cursor", help="Pagination cursor (`queryParamStr`)."),
) -> None:
    """List today's working/entrust orders."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        mkt_list = normalize_markets(market)
        with cli_ctx.create_client() as client:
            items: list[dict[str, Any]] = []
            seen: set[tuple[str, str]] = set()
            for mkt in mkt_list:
                ex = market_to_exchange_type(mkt)
                page = client.orders.query_real_entrust_list(
                    ex,
                    query_count=limit,
                    query_param_str=cursor,
                )
                for order in page:
                    if order.exchange_type and order.exchange_type != ex:
                        continue
                    oid = str(order.entrust_id or "")
                    key = (order.exchange_type or ex, oid)
                    if oid and key in seen:
                        continue
                    if oid:
                        seen.add(key)
                    items.append(order.model_dump(mode="json"))
            return items, client.config.env, False, len(items)

    run_cli_action(ctx, "order list", _run)


@order_app.command("history")
def order_history(
    ctx: typer.Context,
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    start: str = typer.Option(..., "--start", help="Start date YYYYMMDD."),
    end: str = typer.Option(..., "--end", help="End date YYYYMMDD."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
    cursor: str = typer.Option("0", "--cursor", help="Pagination cursor (`queryParamStr`)."),
) -> None:
    """List historical orders for a market and date range."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        ex = market_to_exchange_type(market)
        with cli_ctx.create_client() as client:
            items = client.orders.query_history_entrust_list(
                ex,
                start_date=start,
                end_date=end,
                query_count=limit,
                query_param_str=cursor,
            )
            return [o.model_dump(mode="json") for o in items], client.config.env, False, len(items)

    run_cli_action(ctx, "order history", _run)


@order_app.command("executions")
def order_executions(
    ctx: typer.Context,
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    start: str | None = typer.Option(None, "--start", help="Start date YYYYMMDD."),
    end: str | None = typer.Option(None, "--end", help="End date YYYYMMDD."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
    cursor: str = typer.Option("0", "--cursor", help="Pagination cursor (`queryParamStr`)."),
) -> None:
    """List today's or historical trade executions (fills)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        if (start is None) != (end is None):
            raise ValidationError(
                "Both --start and --end are required for historical executions",
                code="INVALID_DATE_RANGE",
            )
        ex = market_to_exchange_type(market)
        with cli_ctx.create_client() as client:
            if start is not None and end is not None:
                items = client.orders.query_history_deliver_list(
                    ex,
                    start_date=start,
                    end_date=end,
                    query_count=limit,
                    query_param_str=cursor,
                )
            else:
                items = client.orders.query_real_deliver_list(
                    ex,
                    query_count=limit,
                    query_param_str=cursor,
                )
            return [d.model_dump(mode="json") for d in items], client.config.env, False, len(items)

    run_cli_action(ctx, "order executions", _run)


@order_app.command("cond-list")
def order_cond_list(
    ctx: typer.Context,
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    symbol: str | None = typer.Option(None, "--symbol", help="Optional symbol filter."),
    page: int = typer.Option(1, "--page", help="Page number."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
) -> None:
    """List today's conditional orders."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        ex = market_to_exchange_type(market)
        wire_code = parse_symbol(symbol, market=market).wire_code if symbol else None
        with cli_ctx.create_client() as client:
            res = client.orders.query_real_cond_order_list(
                ex,
                stock_code=wire_code,
                page_no=page,
                page_size=limit,
            )
            return res.model_dump(mode="json"), client.config.env, False, len(res.data)

    run_cli_action(ctx, "order cond-list", _run)


@order_app.command("cond-history")
def order_cond_history(
    ctx: typer.Context,
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    start: str = typer.Option(..., "--start", help='Start time "YYYY-MM-DD HH:MM:SS".'),
    end: str = typer.Option(..., "--end", help='End time "YYYY-MM-DD HH:MM:SS".'),
    symbol: str | None = typer.Option(None, "--symbol", help="Optional symbol filter."),
    page: int = typer.Option(1, "--page", help="Page number."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
) -> None:
    """List historical conditional orders."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        ex = market_to_exchange_type(market)
        wire_code = parse_symbol(symbol, market=market).wire_code if symbol else None
        with cli_ctx.create_client() as client:
            res = client.orders.query_history_cond_order_list(
                ex,
                start_time=start,
                end_time=end,
                stock_code=wire_code,
                page_no=page,
                page_size=limit,
            )
            return res.model_dump(mode="json"), client.config.env, False, len(res.data)

    run_cli_action(ctx, "order cond-history", _run)


def _execute_order_command(
    ctx: typer.Context,
    *,
    action: str,
    symbol: str,
    side: str,
    qty: int,
    price: str | None,
    entrust_type: str,
    session: str | None,
    iceberg_size: int | None,
    cond_track: str | None,
    cond_value: str | None,
    valid_days: int | None,
    allow_deviation: bool,
    skip_check: bool,
    dry_run: bool,
    yes: bool,
    confirm: str | None,
) -> None:
    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action=action,
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        with cli_ctx.create_client() as client:
            res = client.trading_service.place_order(
                symbol=symbol,
                side=side,
                quantity=qty,
                price=price,
                entrust_type=entrust_type,
                session_type=session,
                iceberg_display_size=iceberg_size,
                cond_track_type=cond_track,
                cond_value=cond_value,
                valid_days=valid_days,
                allow_price_deviation=allow_deviation,
                check_buying_power=(not skip_check),
                check_quote=(not skip_check),
                dry_run=dry_run,
                confirm_token=(None if dry_run else confirm),
                action=action,
            )
            return res.model_dump(mode="json"), client.config.env, dry_run, 1

    run_cli_action(ctx, action, _run)


def _reject_conditional_on_regular_cmd(entrust_type: str, cmd_name: str) -> None:
    etype = normalize_entrust_type(entrust_type)
    if etype in CONDITIONAL_ENTRUST_TYPES:
        raise ValidationError(
            f"`huasheng order {cmd_name}` is for regular orders (0-11), not conditional "
            f"order type '{entrust_type}' ({etype})",
            code="USE_CONDITIONAL_ORDER_COMMAND",
            hint=(
                "Use `huasheng order take-profit`, `huasheng order stop-loss`, "
                "`huasheng order trailing-stop`, or `huasheng order place` instead "
                "(conditional types 31-36 are exit-only: sell/short-close)."
            ),
        )


def _resolve_conditional_price_mode(
    price: str | None,
    market_order: bool,
    *,
    limit_type: EntrustType,
    market_type: EntrustType,
) -> tuple[str, str | None]:
    has_price = price is not None and price.strip() != ""
    if has_price and market_order:
        raise ValidationError(
            "Pass either --price or --market-order, not both",
            code="INVALID_PRICE_MODE",
            hint=(
                "Use --price for a conditional limit order or --market-order "
                "for US market trigger."
            ),
        )
    if not has_price and not market_order:
        raise ValidationError(
            "Conditional order requires either --price <LIMIT> or --market-order (US only)",
            code="INVALID_PRICE_MODE",
            hint="Pass --price for limit execution or --market-order for US market execution.",
        )
    if market_order:
        return market_type.value, None
    return limit_type.value, price


@order_app.command("buy")
def order_buy(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK, AAPL.US)."),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    price: str | None = typer.Option(
        None, "--price", help="Order price (required for non-market)."
    ),
    entrust_type: str = typer.Option(
        "limit",
        "--type",
        help=(
            "Regular order type (HK: limit|enhanced-limit|auction|auction-limit|special-limit|"
            "dark|odd-lot; US: limit|market|iceberg-limit|hidden-limit; SH/SZ: limit). "
            "Run `huasheng order types` for full matrix."
        ),
    ),
    session: str = typer.Option(
        "0",
        "--session",
        help="Session: 0|regular (default) or 1|extended (US equity limit orders only).",
    ),
    iceberg_size: int | None = typer.Option(None, "--iceberg-size", help="Iceberg display size."),
    allow_deviation: bool = typer.Option(
        False, "--allow-deviation", help="Allow price deviation exceeding max_price_deviation_pct."
    ),
    skip_check: bool = typer.Option(
        False, "--skip-check", help="Skip live quote/buying-power API checks."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a regular Day buy order."""

    def _guard(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        _reject_conditional_on_regular_cmd(entrust_type, "buy")
        raise AssertionError("unreachable")

    try:
        _reject_conditional_on_regular_cmd(entrust_type, "buy")
    except ValidationError:
        run_cli_action(ctx, "order buy", _guard)
        return
    _execute_order_command(
        ctx,
        action="order buy",
        symbol=symbol,
        side=EntrustBs.BUY.value,
        qty=qty,
        price=price,
        entrust_type=entrust_type,
        session=session,
        iceberg_size=iceberg_size,
        cond_track=None,
        cond_value=None,
        valid_days=None,
        allow_deviation=allow_deviation,
        skip_check=skip_check,
        dry_run=dry_run,
        yes=yes,
        confirm=confirm,
    )


@order_app.command("sell")
def order_sell(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK, AAPL.US)."),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    price: str | None = typer.Option(
        None, "--price", help="Order price (required for non-market)."
    ),
    entrust_type: str = typer.Option(
        "limit",
        "--type",
        help=(
            "Regular order type (HK: limit|enhanced-limit|auction|auction-limit|special-limit|"
            "dark|odd-lot; US: limit|market|iceberg-limit|hidden-limit; SH/SZ: limit). "
            "Run `huasheng order types` for full matrix."
        ),
    ),
    session: str = typer.Option(
        "0",
        "--session",
        help="Session: 0|regular (default) or 1|extended (US equity limit orders only).",
    ),
    iceberg_size: int | None = typer.Option(None, "--iceberg-size", help="Iceberg display size."),
    allow_deviation: bool = typer.Option(
        False, "--allow-deviation", help="Allow price deviation exceeding max_price_deviation_pct."
    ),
    skip_check: bool = typer.Option(
        False, "--skip-check", help="Skip live quote/buying-power API checks."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a regular Day sell order."""

    def _guard(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        _reject_conditional_on_regular_cmd(entrust_type, "sell")
        raise AssertionError("unreachable")

    try:
        _reject_conditional_on_regular_cmd(entrust_type, "sell")
    except ValidationError:
        run_cli_action(ctx, "order sell", _guard)
        return
    _execute_order_command(
        ctx,
        action="order sell",
        symbol=symbol,
        side=EntrustBs.SELL.value,
        qty=qty,
        price=price,
        entrust_type=entrust_type,
        session=session,
        iceberg_size=iceberg_size,
        cond_track=None,
        cond_value=None,
        valid_days=None,
        allow_deviation=allow_deviation,
        skip_check=skip_check,
        dry_run=dry_run,
        yes=yes,
        confirm=confirm,
    )


@order_app.command("take-profit")
def order_take_profit(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical HK/US equity symbol (e.g. AAPL.US)."),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    trigger: str = typer.Option(..., "--trigger", help="Take-profit trigger price (>0)."),
    price: str | None = typer.Option(
        None, "--price", help="Limit order price after trigger (type 31)."
    ),
    market_order: bool = typer.Option(
        False,
        "--market-order",
        help="Trigger a market order instead of limit (type 32, US equity only, session 3).",
    ),
    valid_days: int = typer.Option(
        1, "--valid-days", help="Validity window in calendar days (1-100)."
    ),
    side: str = typer.Option(
        "sell", "--side", help="Exit side: sell (2, long exit) or short-close (3, cover)."
    ),
    session: str = typer.Option(
        "regular",
        "--session",
        help="Session: 3|regular, 5|dark (HK), or 7|extended (US limit 31 only).",
    ),
    allow_deviation: bool = typer.Option(
        False, "--allow-deviation", help="Allow limit price deviation from trigger price."
    ),
    skip_check: bool = typer.Option(
        False, "--skip-check", help="Skip live quote/buying-power API checks."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a conditional take-profit exit order (31/32)."""
    try:
        etype, eff_price = _resolve_conditional_price_mode(
            price,
            market_order,
            limit_type=EntrustType.COND_STOP_PROFIT_POINT,
            market_type=EntrustType.COND_STOP_PROFIT_MARKET,
        )
    except ValidationError:
        def _fail(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            _resolve_conditional_price_mode(
                price,
                market_order,
                limit_type=EntrustType.COND_STOP_PROFIT_POINT,
                market_type=EntrustType.COND_STOP_PROFIT_MARKET,
            )
            raise AssertionError("unreachable")

        run_cli_action(ctx, "order take-profit", _fail)
        return

    _execute_order_command(
        ctx,
        action="order take-profit",
        symbol=symbol,
        side=side,
        qty=qty,
        price=eff_price,
        entrust_type=etype,
        session=session,
        iceberg_size=None,
        cond_track=None,
        cond_value=trigger,
        valid_days=valid_days,
        allow_deviation=allow_deviation,
        skip_check=skip_check,
        dry_run=dry_run,
        yes=yes,
        confirm=confirm,
    )


@order_app.command("stop-loss")
def order_stop_loss(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical HK/US equity symbol (e.g. AAPL.US)."),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    trigger: str = typer.Option(..., "--trigger", help="Stop-loss trigger price (>0)."),
    price: str | None = typer.Option(
        None, "--price", help="Limit order price after trigger (type 33)."
    ),
    market_order: bool = typer.Option(
        False,
        "--market-order",
        help="Trigger a market order instead of limit (type 34, US equity only, session 3).",
    ),
    valid_days: int = typer.Option(
        1, "--valid-days", help="Validity window in calendar days (1-100)."
    ),
    side: str = typer.Option(
        "sell", "--side", help="Exit side: sell (2, long exit) or short-close (3, cover)."
    ),
    session: str = typer.Option(
        "regular",
        "--session",
        help="Session: 3|regular, 5|dark (HK), or 7|extended (US limit 33 only).",
    ),
    allow_deviation: bool = typer.Option(
        False, "--allow-deviation", help="Allow limit price deviation from trigger price."
    ),
    skip_check: bool = typer.Option(
        False, "--skip-check", help="Skip live quote/buying-power API checks."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a conditional stop-loss exit order (33/34)."""
    try:
        etype, eff_price = _resolve_conditional_price_mode(
            price,
            market_order,
            limit_type=EntrustType.COND_STOP_LOSS_POINT,
            market_type=EntrustType.COND_STOP_LOSS_MARKET,
        )
    except ValidationError:
        def _fail(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            _resolve_conditional_price_mode(
                price,
                market_order,
                limit_type=EntrustType.COND_STOP_LOSS_POINT,
                market_type=EntrustType.COND_STOP_LOSS_MARKET,
            )
            raise AssertionError("unreachable")

        run_cli_action(ctx, "order stop-loss", _fail)
        return

    _execute_order_command(
        ctx,
        action="order stop-loss",
        symbol=symbol,
        side=side,
        qty=qty,
        price=eff_price,
        entrust_type=etype,
        session=session,
        iceberg_size=None,
        cond_track=None,
        cond_value=trigger,
        valid_days=valid_days,
        allow_deviation=allow_deviation,
        skip_check=skip_check,
        dry_run=dry_run,
        yes=yes,
        confirm=confirm,
    )


@order_app.command("trailing-stop")
def order_trailing_stop(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical HK/US equity symbol (e.g. AAPL.US)."),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    track_by: str = typer.Option(
        ..., "--track-by", help="Tracking mode: pct|percentage|1 or spread|diff|2."
    ),
    value: str = typer.Option(
        ..., "--value", help="Trailing pullback value (pct 0-100 or price spread >0)."
    ),
    price: str | None = typer.Option(
        None, "--price", help="Limit order price after trigger (type 35)."
    ),
    market_order: bool = typer.Option(
        False,
        "--market-order",
        help="Trigger a market order instead of limit (type 36, US equity only, session 3).",
    ),
    valid_days: int = typer.Option(
        1, "--valid-days", help="Validity window in calendar days (1-100)."
    ),
    side: str = typer.Option(
        "sell", "--side", help="Exit side: sell (2, long exit) or short-close (3, cover)."
    ),
    session: str = typer.Option(
        "regular",
        "--session",
        help="Session: 3|regular, 5|dark (HK), or 7|extended (US limit 35 only).",
    ),
    allow_deviation: bool = typer.Option(
        False, "--allow-deviation", help="Allow price deviation warning override."
    ),
    skip_check: bool = typer.Option(
        False, "--skip-check", help="Skip live quote/buying-power API checks."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a conditional trailing stop-loss exit order (35/36)."""
    try:
        etype, eff_price = _resolve_conditional_price_mode(
            price,
            market_order,
            limit_type=EntrustType.COND_TRACK_STOP_LOSS_POINT,
            market_type=EntrustType.COND_TRACK_STOP_LOSS_MARKET,
        )
    except ValidationError:
        def _fail(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            _resolve_conditional_price_mode(
                price,
                market_order,
                limit_type=EntrustType.COND_TRACK_STOP_LOSS_POINT,
                market_type=EntrustType.COND_TRACK_STOP_LOSS_MARKET,
            )
            raise AssertionError("unreachable")

        run_cli_action(ctx, "order trailing-stop", _fail)
        return

    _execute_order_command(
        ctx,
        action="order trailing-stop",
        symbol=symbol,
        side=side,
        qty=qty,
        price=eff_price,
        entrust_type=etype,
        session=session,
        iceberg_size=None,
        cond_track=track_by,
        cond_value=value,
        valid_days=valid_days,
        allow_deviation=allow_deviation,
        skip_check=skip_check,
        dry_run=dry_run,
        yes=yes,
        confirm=confirm,
    )


@order_app.command("place")
def order_place(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical symbol (e.g. AAPL.US, 00700.HK)."),
    side: str = typer.Option(
        ...,
        "--side",
        help="buy (1) | sell (2) | short-close (3, cover) | short-open (4, sell-short).",
    ),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    price: str | None = typer.Option(
        None, "--price", help="Order price (omit for market / conditional market orders)."
    ),
    entrust_type: str = typer.Option(
        ...,
        "--type",
        help=(
            "Order type alias or code (e.g. limit, enhanced-limit, iceberg-limit, "
            "take-profit-limit/31, stop-loss-limit/33, trailing-stop-limit/35). "
            "Run `huasheng order types` for full matrix."
        ),
    ),
    session: str | None = typer.Option(
        None,
        "--session",
        help=(
            "Regular: 0|regular, 1|extended. "
            "Conditional: 3|regular, 5|dark (HK), 7|extended (US)."
        ),
    ),
    iceberg_size: int | None = typer.Option(
        None, "--iceberg-size", help="Iceberg display size (1..qty, required for types 8/9)."
    ),
    cond_track: str | None = typer.Option(
        None,
        "--cond-track",
        help="Trailing stop (35/36) only: 1|pct or 2|spread. Do NOT pass on 31-34 (never 3).",
    ),
    cond_value: str | None = typer.Option(
        None, "--cond-value", help="Conditional trigger price / pct / spread (required for 31-36)."
    ),
    valid_days: int | None = typer.Option(
        None, "--valid-days", help="Conditional valid calendar days: 1-100 (required for 31-36)."
    ),
    allow_deviation: bool = typer.Option(
        False, "--allow-deviation", help="Allow price deviation exceeding max_price_deviation_pct."
    ),
    skip_check: bool = typer.Option(
        False, "--skip-check", help="Skip live quote/buying-power API checks."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) any regular, short, or conditional exit order."""
    _execute_order_command(
        ctx,
        action="order place",
        symbol=symbol,
        side=side,
        qty=qty,
        price=price,
        entrust_type=entrust_type,
        session=session,
        iceberg_size=iceberg_size,
        cond_track=cond_track,
        cond_value=cond_value,
        valid_days=valid_days,
        allow_deviation=allow_deviation,
        skip_check=skip_check,
        dry_run=dry_run,
        yes=yes,
        confirm=confirm,
    )


@order_app.command("modify")
def order_modify(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Order entrustId/condOrderId to modify."),
    symbol: str = typer.Option(..., "--symbol", help="Canonical symbol."),
    qty: int = typer.Option(..., "--qty", help="New order quantity."),
    price: str | None = typer.Option(
        None, "--price", help="New order price (omit for conditional market 32/34/36)."
    ),
    entrust_type: str | None = typer.Option(
        None,
        "--type",
        help="Order type alias/code (required for conditional orders, matching original 31-36).",
    ),
    session: str | None = typer.Option(
        None,
        "--session",
        help="Session: 0|regular, 1|extended (regular) or 3|regular, 5|dark, 7|extended (cond).",
    ),
    cond_track: str | None = typer.Option(
        None,
        "--cond-track",
        help="Trailing stop (35/36) only: 1|pct or 2|spread.",
    ),
    cond_value: str | None = typer.Option(
        None, "--cond-value", help="Updated trigger value (required when modifying 31-36)."
    ),
    valid_days: int | None = typer.Option(
        None, "--valid-days", help="Updated validity in calendar days (1-100, conditional only)."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Modify an existing regular or conditional order (31-36 requires --type & --cond-value)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="order modify",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        with cli_ctx.create_client() as client:
            res = client.trading_service.modify_order(
                order_id=order_id,
                symbol=symbol,
                quantity=qty,
                price=price,
                entrust_type=entrust_type,
                session_type=session,
                cond_track_type=cond_track,
                cond_value=cond_value,
                valid_days=valid_days,
                dry_run=dry_run,
                confirm_token=(None if dry_run else confirm),
                action="order modify",
            )
            return res.model_dump(mode="json"), client.config.env, dry_run, 1

    run_cli_action(ctx, "order modify", _run)


@order_app.command("cancel")
def order_cancel(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Order entrustId/condOrderId to cancel."),
    symbol: str = typer.Option(..., "--symbol", help="Canonical symbol."),
    qty: int | None = typer.Option(None, "--qty", help="Optional original order quantity."),
    price: str | None = typer.Option(None, "--price", help="Optional price."),
    entrust_type: str | None = typer.Option(
        None,
        "--type",
        help="Order type alias/code (required when cancelling conditional orders 31-36).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Cancel a single regular or conditional order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="order cancel",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        with cli_ctx.create_client() as client:
            res = client.trading_service.cancel_order(
                order_id=order_id,
                symbol=symbol,
                quantity=qty,
                price=price,
                entrust_type=entrust_type,
                dry_run=dry_run,
                confirm_token=(None if dry_run else confirm),
                action="order cancel",
            )
            return res.model_dump(mode="json"), client.config.env, dry_run, 1

    run_cli_action(ctx, "order cancel", _run)


@order_app.command("batch-cancel")
def order_batch_cancel(
    ctx: typer.Context,
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    order_ids: str | None = typer.Option(
        None,
        "--order-ids",
        help="Comma-separated entrust IDs (omit to cancel all regular orders in market).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Batch cancel regular orders in one market (does NOT cancel conditional orders 31-36)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="order batch-cancel",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        ex = market_to_exchange_type(market)
        parsed_ids = (
            [part.strip() for part in order_ids.split(",") if part.strip()]
            if order_ids is not None
            else None
        )
        params = {"exchange_type": ex, "entrust_ids": parsed_ids}
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("order batch-cancel", params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "order batch-cancel", params)
            res = client.orders.batch_cancel_orders(ex, parsed_ids)
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "order batch-cancel", _run)


@order_app.command("cancel-all")
def order_cancel_all(
    ctx: typer.Context,
    market: str = typer.Option("all", "--market", help="Market filter: HK|US|SH|SZ|all."),
    symbol: str | None = typer.Option(None, "--symbol", help="Optional symbol filter."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Cancel all open regular orders (does NOT cancel conditional orders 31-36)."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="order cancel-all",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        with cli_ctx.create_client() as client:
            res = client.trading_service.cancel_all_open_orders(
                markets=market,
                symbol=symbol,
                dry_run=dry_run,
                confirm_token=(None if dry_run else confirm),
                action="order cancel-all",
            )
            data = res.model_dump(mode="json") if hasattr(res, "model_dump") else res
            return data, client.config.env, dry_run, 1

    run_cli_action(ctx, "order cancel-all", _run)


__all__ = ["order_app"]
