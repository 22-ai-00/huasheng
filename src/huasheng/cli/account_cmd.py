"""Account, FX, portfolio, cash flow, and pre-trade info CLI commands."""

from __future__ import annotations

from typing import Any

import typer

from huasheng.cli.output import CliContext, run_cli_action
from huasheng.constants import RateType, Routes
from huasheng.errors import ValidationError
from huasheng.models.common import extract_dict
from huasheng.services.portfolio import normalize_markets
from huasheng.services.trading import normalize_entrust_type
from huasheng.symbols import market_to_exchange_type, parse_symbol


def register_account_commands(app: typer.Typer) -> None:
    """Register top-level account, FX, portfolio, and pre-trade commands."""

    @app.command("fx")
    def fx_cmd(
        ctx: typer.Context,
        rate_type: str = typer.Option(
            "exchange",
            "--type",
            help="Rate type: exchange or immediate.",
        ),
    ) -> None:
        """Query HKD/USD/CNY FX rates (`POST /hs/rate/queryList`)."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            rt_key = rate_type.strip().lower()
            if rt_key in ("exchange", "0"):
                rt = RateType.EXCHANGE
            elif rt_key in ("immediate", "1"):
                rt = RateType.IMMEDIATE
            else:
                raise ValidationError(
                    f"Unsupported rate type '{rate_type}'",
                    code="INVALID_RATE_TYPE",
                    hint="Use exchange or immediate",
                )

            with cli_ctx.create_client() as client:
                rates = client.common.query_rate_list(rt)
                if rates:
                    return rates, client.config.env, False, len(rates)
                raw = client.common._post(Routes.HS_QUERY_RATE_LIST, {"rateType": rt.value})
                flat = extract_dict(raw)
                return flat, client.config.env, False, len(flat)

        run_cli_action(ctx, "fx", _run)

    @app.command("assets")
    def assets_cmd(
        ctx: typer.Context,
        market: str = typer.Option(
            "all",
            "--market",
            help="Market filter: HK|US|SH|SZ|all.",
        ),
    ) -> None:
        """Query margin fund balances and buying power per market."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            mkt_list = normalize_markets(market)
            with cli_ctx.create_client() as client:
                results: list[dict[str, Any]] = []
                for mkt in mkt_list:
                    ex = market_to_exchange_type(mkt)
                    info = client.account.query_margin_fund_info(ex)
                    payload = info.model_dump(mode="json")
                    payload["market"] = mkt
                    payload["exchange_type"] = ex
                    results.append(payload)
                return results, client.config.env, False, len(results)

        run_cli_action(ctx, "assets", _run)

    @app.command("positions")
    def positions_cmd(
        ctx: typer.Context,
        market: str = typer.Option(
            "all",
            "--market",
            help="Market filter: HK|US|SH|SZ|all.",
        ),
    ) -> None:
        """Query raw held positions across selected markets."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            mkt_list = normalize_markets(market)
            with cli_ctx.create_client() as client:
                items: list[dict[str, Any]] = []
                seen: set[tuple[str, str]] = set()
                if len(mkt_list) == 4:
                    for pos in client.account.query_holds_list():
                        ex = pos.exchange_type or "K"
                        key = (ex, pos.stock_code.upper())
                        if key not in seen:
                            seen.add(key)
                            items.append(pos.model_dump(mode="json"))
                else:
                    for mkt in mkt_list:
                        ex = market_to_exchange_type(mkt)
                        for pos in client.account.query_holds_list(ex):
                            if pos.exchange_type and pos.exchange_type != ex:
                                continue
                            key = (pos.exchange_type or ex, pos.stock_code.upper())
                            if key not in seen:
                                seen.add(key)
                                items.append(pos.model_dump(mode="json"))
                return items, client.config.env, False, len(items)

        run_cli_action(ctx, "positions", _run)

    @app.command("portfolio")
    def portfolio_cmd(
        ctx: typer.Context,
        market: str = typer.Option(
            "all",
            "--market",
            help="Market filter: HK|US|SH|SZ|all.",
        ),
        base: str = typer.Option(
            "HKD",
            "--base",
            help="Base reporting currency: HKD|USD|CNY.",
        ),
    ) -> None:
        """Compute unified portfolio summary with live quotes and FX conversion."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            with cli_ctx.create_client() as client:
                summary = client.portfolio_service.portfolio_summary(
                    markets=market,
                    base_currency=base,
                )
                return (
                    summary.model_dump(mode="json"),
                    client.config.env,
                    False,
                    len(summary.positions),
                )

        run_cli_action(ctx, "portfolio", _run)

    @app.command("cash-flow")
    def cash_flow_cmd(
        ctx: typer.Context,
        market: str = typer.Option("HK", "--market", help="Market: HK|US|SH|SZ."),
        start: str | None = typer.Option(None, "--start", help="Start date YYYYMMDD."),
        end: str | None = typer.Option(None, "--end", help="End date YYYYMMDD."),
        limit: int = typer.Option(20, "--limit", help="Page size."),
        cursor: str = typer.Option("0", "--cursor", help="Pagination cursor (`queryParamStr`)."),
    ) -> None:
        """Query today's or historical cash flow journal entries."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            if (start is None) != (end is None):
                raise ValidationError(
                    "Both --start and --end are required for historical cash flow",
                    code="INVALID_DATE_RANGE",
                )
            ex = market_to_exchange_type(market)
            with cli_ctx.create_client() as client:
                if start is not None and end is not None:
                    items = client.account.query_history_fund_jour_list(
                        ex,
                        start,
                        end,
                        query_count=limit,
                        query_param_str=cursor,
                    )
                else:
                    items = client.account.query_real_fund_jour_list(
                        ex,
                        query_count=limit,
                        query_param_str=cursor,
                    )
                return (
                    [item.model_dump(mode="json") for item in items],
                    client.config.env,
                    False,
                    len(items),
                )

        run_cli_action(ctx, "cash-flow", _run)

    @app.command("max-qty")
    def max_qty_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK)."),
        price: str = typer.Option(..., "--price", help="Target order price."),
        entrust_type: str = typer.Option("limit", "--type", help="Order type (e.g. limit, 3)."),
    ) -> None:
        """Query maximum buyable/sellable quantity at a target price."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            resolved = parse_symbol(symbol)
            if resolved.exchange_type is None:
                raise ValidationError(
                    "Use `futures max-qty` for futures contracts",
                    code="USE_FUTURES_API",
                )
            etype = normalize_entrust_type(entrust_type)
            with cli_ctx.create_client() as client:
                res = client.orders.query_max_available_asset(
                    resolved.exchange_type,
                    resolved.wire_code,
                    price,
                    etype,
                )
                return res.model_dump(mode="json"), client.config.env, False, 1

        run_cli_action(ctx, "max-qty", _run)

    @app.command("margin")
    def margin_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. AAPL.US)."),
    ) -> None:
        """Query full margin & short-selling ratio info for a symbol."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            resolved = parse_symbol(symbol)
            with cli_ctx.create_client() as client:
                res = client.orders.query_margin_full_info(resolved.data_type, resolved.wire_code)
                return res.model_dump(mode="json"), client.config.env, False, 1

        run_cli_action(ctx, "margin", _run)

    @app.command("short-info")
    def short_info_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. AAPL.US)."),
    ) -> None:
        """Query short-sell borrow availability and interest rate for a symbol."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            resolved = parse_symbol(symbol)
            if resolved.exchange_type is None:
                raise ValidationError(
                    "Short-info is only supported for securities",
                    code="USE_FUTURES_API",
                )
            with cli_ctx.create_client() as client:
                res = client.orders.query_stock_short_info(
                    resolved.exchange_type,
                    resolved.wire_code,
                )
                return res.model_dump(mode="json"), client.config.env, False, 1

        run_cli_action(ctx, "short-info", _run)

    @app.command("extended-support")
    def extended_support_cmd(
        ctx: typer.Context,
        symbol: str = typer.Argument(..., help="Canonical symbol (e.g. AAPL.US)."),
    ) -> None:
        """Check pre-market / post-market / overnight trading eligibility for a symbol."""

        def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
            resolved = parse_symbol(symbol)
            if resolved.exchange_type is None:
                raise ValidationError(
                    "Extended-support is only supported for securities",
                    code="USE_FUTURES_API",
                )
            with cli_ctx.create_client() as client:
                res = client.orders.query_before_and_after_support(
                    resolved.exchange_type,
                    resolved.wire_code,
                )
                return res.model_dump(mode="json"), client.config.env, False, 1

        run_cli_action(ctx, "extended-support", _run)


__all__ = ["register_account_commands"]
