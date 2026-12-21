"""Market data CLI commands (quote, depth, kline, intraday, ticks, broker, options)."""

from __future__ import annotations

from typing import Any

import typer

from huasheng.cli.output import (
    CliContext,
    emit_error,
    emit_success,
    get_cli_context,
    run_cli_action,
)
from huasheng.errors import GatewayError, HuashengError, UpstreamError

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
                try:
                    items = client.market_service.quotes(
                        symbols,
                        session=session,
                        delay=delay,
                        auto_subscribe=(False if no_auto_sub else None),
                    )
                except (UpstreamError, GatewayError) as exc:
                    if (
                        not position_fallback
                        or (isinstance(exc, GatewayError) and exc.subtype == "connect_failed")
                    ):
                        raise
                    try:
                        fallback_items, missing = client.portfolio_service.position_quotes(symbols)
                    except HuashengError:
                        raise exc from None
                    if not fallback_items:
                        raise
                    items = fallback_items
                    degraded = True
                    warnings.append(
                        f"Market data channel unavailable ({exc.message}); returned "
                        f"{len(fallback_items)} quote(s) from Huasheng trade-channel "
                        "position_fallback."
                    )
                    if missing:
                        warnings.append(
                            f"No held position price available for: {', '.join(missing)}"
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
