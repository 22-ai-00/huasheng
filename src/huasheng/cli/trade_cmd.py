"""Stock & option order query and execution CLI commands (`huasheng order ...`)."""

from __future__ import annotations

from typing import Any

import typer

from huasheng.cli.output import CliContext, enforce_confirmation_gate, run_cli_action
from huasheng.constants import EntrustBs
from huasheng.errors import ValidationError
from huasheng.services.portfolio import normalize_markets
from huasheng.symbols import market_to_exchange_type, parse_symbol

order_app = typer.Typer(name="order", help="Query, place, modify, and cancel stock/option orders.")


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
        help="limit|market|enhanced|auction|auction-limit|special|dark|odd|iceberg|hidden",
    ),
    session: str = typer.Option(
        "0", "--session", help="Session type: 0 (regular) or 1 (extended)."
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
    """Place (or preview) a buy order."""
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
        help="limit|market|enhanced|auction|auction-limit|special|dark|odd|iceberg|hidden",
    ),
    session: str = typer.Option(
        "0", "--session", help="Session type: 0 (regular) or 1 (extended)."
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
    """Place (or preview) a sell order."""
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


@order_app.command("place")
def order_place(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical symbol (e.g. AAPL.US)."),
    side: str = typer.Option(..., "--side", help="buy|sell|short-open|short-close."),
    qty: int = typer.Option(..., "--qty", help="Order quantity."),
    price: str | None = typer.Option(None, "--price", help="Order price."),
    entrust_type: str = typer.Option(..., "--type", help="Order type name or code (e.g. 3, 33)."),
    session: str | None = typer.Option(None, "--session", help="Session type: 0|1|3|5|7."),
    iceberg_size: int | None = typer.Option(None, "--iceberg-size", help="Iceberg display size."),
    cond_track: str | None = typer.Option(None, "--cond-track", help="Conditional track: 1|2|3."),
    cond_value: str | None = typer.Option(None, "--cond-value", help="Conditional trigger value."),
    valid_days: int | None = typer.Option(None, "--valid-days", help="Conditional valid days."),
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
    """Place (or preview) any regular, short, or conditional order."""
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
    order_id: str = typer.Argument(..., help="Order entrustId to modify."),
    symbol: str = typer.Option(..., "--symbol", help="Canonical symbol."),
    qty: int = typer.Option(..., "--qty", help="New order quantity."),
    price: str | None = typer.Option(None, "--price", help="New order price."),
    entrust_type: str | None = typer.Option(None, "--type", help="Order type code/name."),
    session: str | None = typer.Option(None, "--session", help="Session type."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Modify an existing working order."""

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
                dry_run=dry_run,
                confirm_token=(None if dry_run else confirm),
                action="order modify",
            )
            return res.model_dump(mode="json"), client.config.env, dry_run, 1

    run_cli_action(ctx, "order modify", _run)


@order_app.command("cancel")
def order_cancel(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Order entrustId to cancel."),
    symbol: str = typer.Option(..., "--symbol", help="Canonical symbol."),
    qty: int | None = typer.Option(None, "--qty", help="Optional quantity."),
    price: str | None = typer.Option(None, "--price", help="Optional price."),
    entrust_type: str | None = typer.Option(None, "--type", help="Optional order type."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Cancel a single order."""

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
        help="Comma-separated entrust IDs (omit to cancel all in market).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Batch cancel specific order IDs (or all orders) in one market."""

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
    """Cancel all open orders (optionally filtered by market and/or symbol)."""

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
