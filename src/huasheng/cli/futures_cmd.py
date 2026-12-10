"""Futures trading CLI commands (`huasheng futures ...`)."""

from __future__ import annotations

from typing import Any

import typer

from huasheng.cli.output import CliContext, enforce_confirmation_gate, run_cli_action
from huasheng.constants import (
    FuturesEntrustBs,
    FuturesEntrustType,
    FuturesOrderOptions,
    FuturesValidTimeType,
)
from huasheng.errors import ValidationError
from huasheng.services.trading import normalize_price_str, validate_decimal_value
from huasheng.symbols import parse_symbol

futures_app = typer.Typer(name="futures", help="Query and trade HK/global futures contracts.")

_FUT_SIDE_MAP: dict[str, FuturesEntrustBs] = {
    "buy": FuturesEntrustBs.BUY,
    "1": FuturesEntrustBs.BUY,
    "sell": FuturesEntrustBs.SELL,
    "2": FuturesEntrustBs.SELL,
}

_FUT_TYPE_MAP: dict[str, FuturesEntrustType] = {
    "limit": FuturesEntrustType.LIMIT,
    "0": FuturesEntrustType.LIMIT,
    "auction": FuturesEntrustType.AUCTION,
    "1": FuturesEntrustType.AUCTION,
    "market": FuturesEntrustType.MARKET,
    "2": FuturesEntrustType.MARKET,
}


def _resolve_contract(contract: str) -> str:
    res = parse_symbol(contract, security_type=(None if "." in contract else "future"))
    return res.wire_code


def _norm_fut_side(side: str) -> str:
    key = side.strip().lower()
    if key in _FUT_SIDE_MAP:
        return _FUT_SIDE_MAP[key].value
    raise ValidationError(
        f"Unsupported futures side '{side}'",
        code="INVALID_SIDE",
        hint="Use buy or sell",
    )


def _norm_fut_type(entrust_type: str) -> str:
    key = entrust_type.strip().lower()
    if key in _FUT_TYPE_MAP:
        return _FUT_TYPE_MAP[key].value
    raise ValidationError(
        f"Unsupported futures order type '{entrust_type}'",
        code="INVALID_ENTRUST_TYPE",
        hint="Use limit, auction, or market",
    )


@futures_app.command("info")
def futures_info(
    ctx: typer.Context,
    contracts: list[str] = typer.Argument(..., help="Futures contracts (e.g. HSI2506.HK MNQ2506)."),
) -> None:
    """Query futures contract specifications."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        codes = [_resolve_contract(c) for c in contracts]
        with cli_ctx.create_client() as client:
            items = client.futures.query_product_info(codes)
            return [i.model_dump(mode="json") for i in items], client.config.env, False, len(items)

    run_cli_action(ctx, "futures info", _run)


@futures_app.command("funds")
def futures_funds(ctx: typer.Context) -> None:
    """Query futures account fund balances and margin."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            res = client.futures.query_fund_info()
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "futures funds", _run)


@futures_app.command("positions")
def futures_positions(ctx: typer.Context) -> None:
    """Query futures positions and fund summary."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            res = client.futures.query_holds_list()
            return res.model_dump(mode="json"), client.config.env, False, len(res.holds_list)

    run_cli_action(ctx, "futures positions", _run)


@futures_app.command("max-qty")
def futures_max_qty(
    ctx: typer.Context,
    contract: str = typer.Argument(..., help="Futures contract (e.g. HSI2506.HK)."),
) -> None:
    """Query maximum buyable/sellable contracts."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        code = _resolve_contract(contract)
        with cli_ctx.create_client() as client:
            res = client.futures.query_max_buy_sell_amount(code)
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "futures max-qty", _run)


@futures_app.command("orders")
def futures_orders(ctx: typer.Context) -> None:
    """List today's futures orders."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            items = client.futures.query_real_entrust_list()
            return [i.model_dump(mode="json") for i in items], client.config.env, False, len(items)

    run_cli_action(ctx, "futures orders", _run)


@futures_app.command("history-orders")
def futures_history_orders(
    ctx: typer.Context,
    start: str = typer.Option(..., "--start", help="Start date YYYYMMDD."),
    end: str = typer.Option(..., "--end", help="End date YYYYMMDD."),
    page: int = typer.Option(1, "--page", help="Page number."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
) -> None:
    """List historical futures orders."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            res = client.futures.query_history_entrust_list(
                start_date=start,
                end_date=end,
                page_no=page,
                page_size=limit,
            )
            return res.model_dump(mode="json"), client.config.env, False, len(res.data)

    run_cli_action(ctx, "futures history-orders", _run)


@futures_app.command("executions")
def futures_executions(ctx: typer.Context) -> None:
    """List today's futures executions."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            items = client.futures.query_real_deliver_list()
            return [i.model_dump(mode="json") for i in items], client.config.env, False, len(items)

    run_cli_action(ctx, "futures executions", _run)


@futures_app.command("history-executions")
def futures_history_executions(
    ctx: typer.Context,
    start: str = typer.Option(..., "--start", help="Start date YYYYMMDD."),
    end: str = typer.Option(..., "--end", help="End date YYYYMMDD."),
    page: int = typer.Option(1, "--page", help="Page number."),
    limit: int = typer.Option(20, "--limit", help="Page size."),
) -> None:
    """List historical futures executions."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        with cli_ctx.create_client() as client:
            res = client.futures.query_history_deliver_list(
                start_date=start,
                end_date=end,
                page_no=page,
                page_size=limit,
            )
            return res.model_dump(mode="json"), client.config.env, False, len(res.data)

    run_cli_action(ctx, "futures history-executions", _run)


@futures_app.command("place")
def futures_place(
    ctx: typer.Context,
    contract: str = typer.Argument(..., help="Futures contract (e.g. HSI2506.HK)."),
    side: str = typer.Option(..., "--side", help="buy or sell."),
    qty: int = typer.Option(..., "--qty", help="Number of contracts."),
    price: str | None = typer.Option(None, "--price", help="Order price (required for limit)."),
    entrust_type: str = typer.Option("limit", "--type", help="limit|auction|market."),
    valid_type: str = typer.Option(
        FuturesValidTimeType.VALID_TODAY.value,
        "--valid-type",
        help="Validity type: 0|1|2|3|4.",
    ),
    valid_date: str | None = typer.Option(None, "--valid-date", help="Expiry date YYYYMMDD."),
    order_options: str = typer.Option(
        FuturesOrderOptions.DEFAULT.value,
        "--order-options",
        help="0 (default) or 1 (next day).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a futures order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="futures place",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        code = _resolve_contract(contract)
        bs = _norm_fut_side(side)
        ftype = _norm_fut_type(entrust_type)
        if qty <= 0:
            raise ValidationError("Futures qty must be greater than 0", code="INVALID_QUANTITY")
        if ftype == FuturesEntrustType.LIMIT.value:
            if price is None or str(price).strip() == "":
                raise ValidationError("Limit futures order requires --price", code="MISSING_PRICE")
            price_dec = validate_decimal_value(
                price,
                field_name="Futures price",
                code="INVALID_PRICE",
                allow_zero=False,
            )
            wire_price = str(price).strip()
            norm_price = normalize_price_str(price_dec)
        elif price is not None and str(price).strip() != "":
            price_dec = validate_decimal_value(
                price,
                field_name="Futures price",
                code="INVALID_PRICE",
                allow_zero=True,
            )
            wire_price = str(price).strip()
            norm_price = normalize_price_str(price_dec)
        else:
            wire_price = ""
            norm_price = ""

        norm_params: dict[str, Any] = {
            "stock_code": code,
            "entrust_type": ftype,
            "entrust_price": norm_price,
            "entrust_amount": str(qty),
            "entrust_bs": bs,
            "valid_time_type": str(valid_type),
            "valid_time": valid_date,
            "order_options": str(order_options),
        }
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("futures place", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "futures place", norm_params)
            res = client.futures.place_order(
                stock_code=code,
                entrust_type=ftype,
                entrust_price=wire_price,
                entrust_amount=qty,
                entrust_bs=bs,
                valid_time_type=valid_type,
                valid_time=valid_date,
                order_options=order_options,
            )
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "futures place", _run)


@futures_app.command("modify")
def futures_modify(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Futures entrustId."),
    contract: str = typer.Option(..., "--contract", help="Futures contract code."),
    side: str = typer.Option(..., "--side", help="buy or sell."),
    qty: int = typer.Option(..., "--qty", help="Updated number of contracts."),
    price: str = typer.Option(..., "--price", help="Updated order price."),
    valid_type: str = typer.Option(
        FuturesValidTimeType.VALID_TODAY.value,
        "--valid-type",
        help="Validity type: 0|1|2|3|4.",
    ),
    valid_date: str | None = typer.Option(None, "--valid-date", help="Expiry date YYYYMMDD."),
    order_options: str = typer.Option(
        FuturesOrderOptions.DEFAULT.value,
        "--order-options",
        help="0 (default) or 1 (next day).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Modify an existing futures order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="futures modify",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        code = _resolve_contract(contract)
        bs = _norm_fut_side(side)
        if qty <= 0:
            raise ValidationError("Futures qty must be greater than 0", code="INVALID_QUANTITY")
        price_dec = validate_decimal_value(
            price,
            field_name="Futures price",
            code="INVALID_PRICE",
            allow_zero=False,
        )
        norm_price = normalize_price_str(price_dec)

        norm_params: dict[str, Any] = {
            "entrust_id": order_id.strip(),
            "stock_code": code,
            "entrust_price": norm_price,
            "entrust_amount": str(qty),
            "entrust_bs": bs,
            "valid_time_type": str(valid_type),
            "valid_time": valid_date,
            "order_options": str(order_options),
        }
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("futures modify", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "futures modify", norm_params)
            res = client.futures.modify_order(
                entrust_id=order_id.strip(),
                stock_code=code,
                entrust_price=str(price).strip(),
                entrust_amount=qty,
                entrust_bs=bs,
                valid_time_type=valid_type,
                valid_time=valid_date,
                order_options=order_options,
            )
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "futures modify", _run)


@futures_app.command("cancel")
def futures_cancel(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Futures entrustId."),
    contract: str = typer.Option(..., "--contract", help="Futures contract code."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Cancel a futures order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="futures cancel",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        code = _resolve_contract(contract)
        norm_params = {"entrust_id": order_id.strip(), "stock_code": code}
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("futures cancel", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "futures cancel", norm_params)
            res = client.futures.cancel_order(entrust_id=order_id.strip(), stock_code=code)
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "futures cancel", _run)


__all__ = ["futures_app"]
