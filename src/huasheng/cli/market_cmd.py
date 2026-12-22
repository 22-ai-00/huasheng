"""Market data CLI commands (quote, depth, kline, intraday, ticks, broker, options)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import typer

from huasheng.cli.output import (
    CliContext,
    emit_error,
    emit_success,
    get_cli_context,
    run_cli_action,
)
from huasheng.errors import GatewayError, HuashengError
from huasheng.services.market import QuoteItem
from huasheng.symbols import parse_symbol


def _merge_quote_items(
    requested_symbols: Sequence[str],
    live_items: Sequence[QuoteItem],
    fallback_items: Sequence[QuoteItem],
) -> list[QuoteItem]:
    """Merge live and position_fallback quotes in requested symbol order."""
    by_symbol: dict[str, QuoteItem] = {}
    unmatched_live: list[QuoteItem] = []
    for item in live_items:
        if item.symbol:
            key = item.symbol.upper()
            if key not in by_symbol:
                by_symbol[key] = item
            else:
                unmatched_live.append(item)
        else:
            unmatched_live.append(item)
    for item in fallback_items:
        if item.symbol:
            by_symbol.setdefault(item.symbol.upper(), item)

    ordered: list[QuoteItem] = []
    seen_keys: set[str] = set()
    for sym in requested_symbols:
        try:
            key = parse_symbol(sym).canonical.upper()
        except HuashengError:
            key = sym.strip().upper()
        if key in seen_keys:
            continue
        merged_item = by_symbol.get(key)
        if merged_item is not None:
            ordered.append(merged_item)
            seen_keys.add(key)

    for item in live_items:
        if item.symbol and item.symbol.upper() not in seen_keys:
            ordered.append(item)
            seen_keys.add(item.symbol.upper())
    for item in fallback_items:
        if item.symbol and item.symbol.upper() not in seen_keys:
            ordered.append(item)
            seen_keys.add(item.symbol.upper())
    ordered.extend(unmatched_live)
    return ordered

options_app = typer.Typer(name="options", help="Query US option expiration dates and chains.")


@options_app.command("dates")
def options_dates(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Underlying US symbol (e.g. AAPL.US)."),
) -> None:
    """List US option expiration dates."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            dates = client.market_service.option_expire_dates(symbol)
            return dates, client.config.env, False, len(dates)

    run_cli_action(ctx, "options dates", _run)


@options_app.command("chain")
def options_chain(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Underlying US symbol (e.g. AAPL.US)."),
    expire: str = typer.Option(..., "--expire", help="Expiration date (YYYY/MM/DD)."),
    moneyness: str | None = typer.Option(
        None,
        "--moneyness",
        help="Filter moneyness: in or out.",
    ),
    side: str | None = typer.Option(
        None,
        "--side",
        help="Filter option side: call or put.",
    ),
) -> None:
    """Query US option chain contract codes for an expiration date."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            codes = client.market_service.option_chain(
                symbol,
                expire_date=expire,
                moneyness=moneyness,
                side=side,
            )
            return codes, client.config.env, False, len(codes)

    run_cli_action(ctx, "options chain", _run)


def register_market_commands(app: typer.Typer) -> None:
    """Register top-level market data commands and `options` sub-app."""

    @app.command("quote")
    def quote_cmd(
        ctx: typer.Context,
        symbols: list[str] = typer.Argument(..., help="Canonical symbols (e.g. 00700.HK AAPL.US)."),
        session: str | None = typer.Option(
            None,
            "--session",
            help="Market session: regular|pre|post|overnight|hk.",
        ),
        delay: bool = typer.Option(False, "--delay", help="Request delayed quote if applicable."),
        no_auto_sub: bool = typer.Option(
            False,
            "--no-auto-sub",
            help="Skip automatic /hq/Subscribe call before querying.",
        ),
        position_fallback: bool = typer.Option(
            True,
            "--position-fallback/--no-position-fallback",
            help=(
                "Fall back to Huasheng trade-channel positions last_price when the "
                "market-data channel is unavailable."
            ),
        ),
    ) -> None:
        """Fetch batched real-time basic quotes with computed change and change_pct."""
        cli_ctx = get_cli_context(ctx)
        try:
            with cli_ctx.create_client() as client:
                env_name = client.config.env
                warnings: list[str] = []
                degraded = False
                batch = client.market_service.quotes_batch(
                    symbols,
                    session=session,
                    delay=delay,
                    auto_subscribe=(False if no_auto_sub else None),
                )
                items = list(batch.items)
                still_missing = list(batch.missing_symbols)
                if batch.has_channel_failure:
                    primary_error = batch.primary_error
                    assert primary_error is not None
                    if not position_fallback:
                        err = batch.build_error()
                        assert err is not None
                        raise err
                    fallback_items: list[QuoteItem] = []
                    fallback_error: HuashengError | None = None
                    if batch.missing_symbols:
                        try:
                            fallback_items, still_missing = (
                                client.portfolio_service.position_quotes(batch.missing_symbols)
                            )
                        except HuashengError as fb_exc:
                            if (
                                isinstance(fb_exc, GatewayError)
                                and fb_exc.subtype == "connect_failed"
                            ):
                                raise
                            if not batch.items:
                                err = batch.build_error()
                                assert err is not None
                                raise err from None
                            fallback_error = fb_exc
                    items = _merge_quote_items(batch.requested_symbols, batch.items, fallback_items)
                    if not items:
                        err = batch.build_error()
                        assert err is not None
                        raise err
                    degraded = True
                    if batch.items and fallback_items:
                        warnings.append(
                            f"Market data channel partially unavailable ({primary_error.message}); "
                            f"kept {len(batch.items)} live quote(s) and filled "
                            f"{len(fallback_items)} missing symbol(s) from Huasheng trade-channel "
                            "position_fallback."
                        )
                    elif fallback_items:
                        warnings.append(
                            f"Market data channel unavailable ({primary_error.message}); returned "
                            f"{len(fallback_items)} quote(s) from Huasheng trade-channel "
                            "position_fallback."
                        )
                    elif still_missing:
                        warnings.append(
                            f"Market data channel partially unavailable ({primary_error.message}); "
                            f"kept {len(batch.items)} live quote(s), missing {len(still_missing)} "
                            f"symbol(s): {', '.join(still_missing)}."
                        )
                    else:
                        warnings.append(
                            f"Market data channel partially unavailable ({primary_error.message}); "
                            f"kept {len(batch.items)} live quote(s)."
                        )
                    if fallback_error is not None:
                        warnings.append(
                            "Huasheng trade-channel position_fallback unavailable "
                            f"({fallback_error.message}) for: {', '.join(still_missing)}"
                        )
                    elif still_missing:
                        warnings.append(
                            f"No held position price available for: {', '.join(still_missing)}"
                        )
                elif batch.missing_symbols:
                    fallback_items = []
                    fallback_error = None
                    if position_fallback:
                        try:
                            fallback_items, still_missing = (
                                client.portfolio_service.position_quotes(batch.missing_symbols)
                            )
                        except HuashengError as fb_exc:
                            if (
                                isinstance(fb_exc, GatewayError)
                                and fb_exc.subtype == "connect_failed"
                            ):
                                raise
                            fallback_error = fb_exc
                    items = _merge_quote_items(batch.requested_symbols, batch.items, fallback_items)
                    degraded = True
                    if fallback_items:
                        warnings.append(
                            f"Live quote unavailable for {len(fallback_items)} symbol(s); filled "
                            "from Huasheng trade-channel position_fallback."
                        )
                    if fallback_error is not None:
                        warnings.append(
                            "Huasheng trade-channel position_fallback unavailable "
                            f"({fallback_error.message}) for: {', '.join(still_missing)}"
                        )
                    elif still_missing:
                        warnings.append(
                            "No live quote or held position price available for: "
                            f"{', '.join(still_missing)}"
                        )
                emit_success(
                    cli_ctx,
                    "quote",
                    [item.model_dump(mode="json") for item in items],
                    env=env_name,
                    dry_run=False,
                    count=len(items),
                    warnings=warnings or None,
                    degraded=degraded,
                    missing_symbols=still_missing or None,
                )
        except HuashengError as exc:
            emit_error(cli_ctx, exc, command="quote")

    @app.command("depth")
    def depth_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK, AAPL.US)."),
        session: str | None = typer.Option(
            None,
            "--session",
            help="Market session: regular|pre|post|overnight|hk.",
        ),
        book: str = typer.Option(
            "default",
            "--book",
            help="Depth book type: default|totalview|arca.",
        ),
    ) -> None:
        """Fetch level-2 order book depth."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                ob = client.market_service.order_book(
                    symbol,
                    session=session,
                    depth_book_type=book,
                )
                return ob.model_dump(mode="json"), client.config.env, False, 1

        run_cli_action(ctx, "depth", _run)

    @app.command("kline")
    def kline_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. AAPL.US)."),
        period: str = typer.Option(
            "day",
            "--period",
            help="Timeframe: 1m|3m|5m|15m|30m|60m|120m|day|5d|week|month|quarter|year.",
        ),
        count: int = typer.Option(30, "--count", help="Number of bars (1-1500)."),
        start: str | None = typer.Option(None, "--start", help="Start date YYYYMMDD."),
        adjust: str = typer.Option("qfq", "--adjust", help="Price adjustment: qfq|hfq|none."),
        direction: str = typer.Option("left", "--direction", help="Query direction: left|right."),
    ) -> None:
        """Fetch historical OHLCV candlestick bars."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                data = client.market_service.kline(
                    symbol,
                    period=period,
                    start_date=start,
                    limit=count,
                    adjust=adjust,
                    direction=direction,
                )
                return data.model_dump(mode="json"), client.config.env, False, len(data.kline)

        run_cli_action(ctx, "kline", _run)

    @app.command("intraday")
    def intraday_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK)."),
        session: str | None = typer.Option(
            None,
            "--session",
            help="Market session: regular|pre|post|overnight|hk.",
        ),
    ) -> None:
        """Fetch intraday time-share curve."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                data = client.market_service.intraday(symbol, session=session)
                return data.model_dump(mode="json"), client.config.env, False, len(data.time_share)

        run_cli_action(ctx, "intraday", _run)

    @app.command("ticks")
    def ticks_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK)."),
        limit: int = typer.Option(50, "--limit", help="Number of ticks (1-1000)."),
        session: str | None = typer.Option(
            None,
            "--session",
            help="Market session: regular|pre|post|overnight|hk.",
        ),
    ) -> None:
        """Fetch recent tick-by-tick trades."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                data = client.market_service.ticks(symbol, limit=limit, session=session)
                return data.model_dump(mode="json"), client.config.env, False, len(data.ticker)

        run_cli_action(ctx, "ticks", _run)

    @app.command("broker")
    def broker_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="HK symbol (e.g. 00700.HK)."),
    ) -> None:
        """Fetch HK broker queue (HK symbols only)."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                data = client.market_service.broker(symbol)
                return data.model_dump(mode="json"), client.config.env, False, 1

        run_cli_action(ctx, "broker", _run)

    @app.command("overnight-codes")
    def overnight_codes_cmd(ctx: typer.Context) -> None:
        """List US symbols supporting overnight trading."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                codes = client.market_service.overnight_codes()
                return codes, client.config.env, False, len(codes)

        run_cli_action(ctx, "overnight-codes", _run)

    app.add_typer(options_app, name="options")


__all__ = ["options_app", "register_market_commands"]
