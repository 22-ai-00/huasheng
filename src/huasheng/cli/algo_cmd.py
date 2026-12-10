"""Algorithmic trading CLI commands (`huasheng algo ...`)."""

from __future__ import annotations

from typing import Any

import typer

from huasheng.cli.output import CliContext, enforce_confirmation_gate, run_cli_action
from huasheng.constants import AlgoActionType, AlgoEntrustType, AlgoSensitivity, AlgoType
from huasheng.errors import ValidationError
from huasheng.services.trading import (
    normalize_price_str,
    normalize_side,
    validate_decimal_value,
)
from huasheng.symbols import market_to_exchange_type, parse_symbol

algo_app = typer.Typer(name="algo", help="Query, place, modify, and control algo orders.")

_STRATEGY_MAP: dict[str, AlgoType] = {
    "vwap": AlgoType.VWAP,
    "1": AlgoType.VWAP,
    "twap": AlgoType.TWAP,
    "1001": AlgoType.TWAP,
    "iceberg": AlgoType.ICE_BERG,
    "ice_berg": AlgoType.ICE_BERG,
    "1002": AlgoType.ICE_BERG,
    "tpov": AlgoType.TPOV,
    "1003": AlgoType.TPOV,
    "inline": AlgoType.INLINE,
    "1005": AlgoType.INLINE,
}

_ALGO_ENTRUST_TYPE_MAP: dict[str, AlgoEntrustType] = {
    "limit": AlgoEntrustType.LIMIT,
    "1": AlgoEntrustType.LIMIT,
    "market": AlgoEntrustType.MARKET,
    "2": AlgoEntrustType.MARKET,
}

_SENSITIVITY_MAP: dict[str, AlgoSensitivity] = {
    "neutral": AlgoSensitivity.NEUTRAL,
    "1": AlgoSensitivity.NEUTRAL,
    "aggressive": AlgoSensitivity.AGGRESSIVE,
    "2": AlgoSensitivity.AGGRESSIVE,
    "passive": AlgoSensitivity.PASSIVE,
    "3": AlgoSensitivity.PASSIVE,
}

_ACTION_MAP: dict[str, AlgoActionType] = {
    "start": AlgoActionType.START,
    "1": AlgoActionType.START,
    "stop": AlgoActionType.STOP,
    "2": AlgoActionType.STOP,
    "suspend": AlgoActionType.SUSPEND,
    "3": AlgoActionType.SUSPEND,
    "resume": AlgoActionType.RESUME,
    "4": AlgoActionType.RESUME,
}


def _norm_strategy(val: str) -> str:
    key = val.strip().lower()
    if key in _STRATEGY_MAP:
        return _STRATEGY_MAP[key].value
    raise ValidationError(
        f"Unsupported algo strategy '{val}'",
        code="INVALID_ALGO_STRATEGY",
        hint="Use vwap, twap, iceberg, tpov, or inline",
    )


def _norm_algo_entrust_type(val: str) -> str:
    key = val.strip().lower()
    if key in _ALGO_ENTRUST_TYPE_MAP:
        return _ALGO_ENTRUST_TYPE_MAP[key].value
    raise ValidationError(
        f"Unsupported algo entrust_type '{val}'",
        code="INVALID_ALGO_ENTRUST_TYPE",
        hint="Use limit or market",
    )


def _norm_sensitivity(val: str) -> str:
    key = val.strip().lower()
    if key in _SENSITIVITY_MAP:
        return _SENSITIVITY_MAP[key].value
    raise ValidationError(
        f"Unsupported algo sensitivity '{val}'",
        code="INVALID_ALGO_SENSITIVITY",
        hint="Use neutral, aggressive, or passive",
    )


def _norm_action(val: str) -> str:
    key = val.strip().lower()
    if key in _ACTION_MAP:
        return _ACTION_MAP[key].value
    raise ValidationError(
        f"Unsupported algo action '{val}'",
        code="INVALID_ALGO_ACTION",
        hint="Use start, stop, suspend, or resume",
    )


@algo_app.command("list")
def algo_list(
    ctx: typer.Context,
    start: str = typer.Option(..., "--start", help="Start date YYYYMMDD."),
    end: str = typer.Option(..., "--end", help="End date YYYYMMDD."),
    market: str | None = typer.Option(None, "--market", help="Optional market: HK|US|SH|SZ."),
    symbol: str | None = typer.Option(None, "--symbol", help="Optional symbol filter."),
    page: int = typer.Option(1, "--page", help="Page number."),
    limit: int = typer.Option(30, "--limit", help="Page size."),
) -> None:
    """List master algorithmic orders."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        ex = market_to_exchange_type(market) if market else None
        wire_code: str | None = None
        if symbol:
            res = parse_symbol(symbol, market=market)
            wire_code = res.wire_code
            if ex is None:
                ex = res.exchange_type

        with cli_ctx.create_client() as client:
            orders = client.algo.query_order_list(
                start_date=start,
                end_date=end,
                page_no=page,
                page_size=limit,
                exchange_type=ex,
                stock_code=wire_code,
            )
            return (
                [o.model_dump(mode="json") for o in orders],
                client.config.env,
                False,
                len(orders),
            )

    run_cli_action(ctx, "algo list", _run)


@algo_app.command("sub-orders")
def algo_sub_orders(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Master algo orderId."),
    date: str = typer.Option(..., "--date", help="Trade date YYYYMMDD."),
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
) -> None:
    """List child entrust IDs for a master algo order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        ex = market_to_exchange_type(market)
        with cli_ctx.create_client() as client:
            ids = client.algo.query_sub_order_id_list(
                order_id=order_id,
                trade_date=date,
                exchange_type=ex,
            )
            return ids, client.config.env, False, len(ids)

    run_cli_action(ctx, "algo sub-orders", _run)


@algo_app.command("place")
def algo_place(
    ctx: typer.Context,
    symbol: str = typer.Argument(..., help="Canonical symbol (e.g. 00700.HK)."),
    side: str = typer.Option(..., "--side", help="buy or sell."),
    qty: int = typer.Option(..., "--qty", help="Total order quantity."),
    price: str = typer.Option(..., "--price", help="Limit/reference price."),
    strategy: str = typer.Option(..., "--strategy", help="vwap|twap|iceberg|tpov|inline."),
    entrust_type: str = typer.Option(..., "--entrust-type", help="limit|market."),
    session: str = typer.Option(..., "--session", help="Session type: 0|1."),
    max_volume: int = typer.Option(..., "--max-volume", help="Max volume per child slice."),
    sensitivity: str = typer.Option(..., "--sensitivity", help="neutral|aggressive|passive."),
    start_time: str | None = typer.Option(None, "--start-time", help="Start time HHMMSS."),
    end_time: str | None = typer.Option(None, "--end-time", help="End time HHMMSS."),
    min_amount: str | None = typer.Option(None, "--min-amount", help="Minimum child order amount."),
    show_qty: int | None = typer.Option(None, "--show-qty", help="Iceberg display quantity."),
    qty_percent: int | None = typer.Option(None, "--qty-percent", help="Participation % (1-99)."),
    interval: int | None = typer.Option(None, "--interval", help="Slice interval in seconds."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Place (or preview) a master algorithmic order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="algo place",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        resolved = parse_symbol(symbol)
        if resolved.exchange_type is None:
            raise ValidationError("Algo orders require securities symbols", code="USE_FUTURES_API")
        if qty <= 0 or max_volume <= 0:
            raise ValidationError("qty and max_volume must be positive", code="INVALID_QUANTITY")
        algo_etype = _norm_algo_entrust_type(entrust_type)
        price_dec = validate_decimal_value(
            price,
            field_name="Algo order price",
            code="INVALID_PRICE",
            allow_zero=(algo_etype == AlgoEntrustType.MARKET.value),
        )
        norm_price = normalize_price_str(price_dec)
        norm_min_amt: str | None = None
        if min_amount is not None:
            min_amt_dec = validate_decimal_value(
                min_amount,
                field_name="min_amount",
                code="INVALID_MIN_AMOUNT",
                allow_zero=False,
            )
            norm_min_amt = normalize_price_str(min_amt_dec)

        norm_params: dict[str, Any] = {
            "stock_code": resolved.wire_code,
            "exchange_type": resolved.exchange_type,
            "entrust_type": algo_etype,
            "entrust_price": norm_price,
            "entrust_amount": str(qty),
            "entrust_bs": normalize_side(side),
            "target_strategy": _norm_strategy(strategy),
            "session_type": str(session),
            "max_volume": str(max_volume),
            "sensitivity": _norm_sensitivity(sensitivity),
            "orig_start_time": start_time,
            "orig_end_time": end_time,
            "min_amount": norm_min_amt,
            "show_qty": str(show_qty) if show_qty is not None else None,
            "qty_percent": str(qty_percent) if qty_percent is not None else None,
            "interval": interval,
        }
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("algo place", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "algo place", norm_params)
            res = client.algo.add_order(
                stock_code=norm_params["stock_code"],
                exchange_type=norm_params["exchange_type"],
                entrust_type=norm_params["entrust_type"],
                entrust_price=norm_params["entrust_price"],
                entrust_amount=qty,
                entrust_bs=norm_params["entrust_bs"],
                target_strategy=norm_params["target_strategy"],
                session_type=norm_params["session_type"],
                max_volume=max_volume,
                sensitivity=norm_params["sensitivity"],
                orig_start_time=start_time,
                orig_end_time=end_time,
                min_amount=min_amount,
                show_qty=show_qty,
                qty_percent=qty_percent,
                interval=interval,
            )
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "algo place", _run)


@algo_app.command("modify")
def algo_modify(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Master algo orderId."),
    symbol: str = typer.Option(..., "--symbol", help="Canonical symbol."),
    qty: int = typer.Option(..., "--qty", help="Updated total quantity."),
    price: str = typer.Option(..., "--price", help="Updated limit/reference price."),
    max_volume: int | None = typer.Option(None, "--max-volume", help="Max volume per slice."),
    sensitivity: str | None = typer.Option(
        None, "--sensitivity", help="neutral|aggressive|passive."
    ),
    start_time: str | None = typer.Option(None, "--start-time", help="Start time HHMMSS."),
    end_time: str | None = typer.Option(None, "--end-time", help="End time HHMMSS."),
    min_amount: str | None = typer.Option(None, "--min-amount", help="Minimum child order amount."),
    show_qty: int | None = typer.Option(None, "--show-qty", help="Iceberg display quantity."),
    qty_percent: int | None = typer.Option(None, "--qty-percent", help="Participation %."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Modify a master algorithmic order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="algo modify",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        resolved = parse_symbol(symbol)
        if resolved.exchange_type is None:
            raise ValidationError("Algo orders require securities symbols", code="USE_FUTURES_API")
        if qty <= 0:
            raise ValidationError("qty must be positive", code="INVALID_QUANTITY")
        price_dec = validate_decimal_value(
            price,
            field_name="Algo order price",
            code="INVALID_PRICE",
            allow_zero=False,
        )
        norm_price = normalize_price_str(price_dec)
        norm_min_amt: str | None = None
        if min_amount is not None:
            min_amt_dec = validate_decimal_value(
                min_amount,
                field_name="min_amount",
                code="INVALID_MIN_AMOUNT",
                allow_zero=False,
            )
            norm_min_amt = normalize_price_str(min_amt_dec)

        norm_sens = _norm_sensitivity(sensitivity) if sensitivity is not None else None
        norm_params: dict[str, Any] = {
            "order_id": order_id.strip(),
            "exchange_type": resolved.exchange_type,
            "stock_code": resolved.wire_code,
            "entrust_price": norm_price,
            "entrust_amount": str(qty),
            "orig_start_time": start_time,
            "orig_end_time": end_time,
            "max_volume": str(max_volume) if max_volume is not None else None,
            "min_amount": norm_min_amt,
            "sensitivity": norm_sens,
            "show_qty": str(show_qty) if show_qty is not None else None,
            "qty_percent": str(qty_percent) if qty_percent is not None else None,
        }
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("algo modify", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "algo modify", norm_params)
            res = client.algo.modify_order(
                order_id=order_id.strip(),
                exchange_type=resolved.exchange_type,
                stock_code=resolved.wire_code,
                entrust_price=str(price),
                entrust_amount=qty,
                orig_start_time=start_time,
                orig_end_time=end_time,
                max_volume=max_volume,
                min_amount=min_amount,
                sensitivity=norm_sens,
                show_qty=show_qty,
                qty_percent=qty_percent,
            )
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "algo modify", _run)


@algo_app.command("cancel")
def algo_cancel(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Master algo orderId."),
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Cancel a master algorithmic order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="algo cancel",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        ex = market_to_exchange_type(market)
        norm_params = {"exchange_type": ex, "order_id": order_id.strip()}
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("algo cancel", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "algo cancel", norm_params)
            res = client.algo.cancel_order(exchange_type=ex, order_id=order_id.strip())
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "algo cancel", _run)


@algo_app.command("cancel-sub")
def algo_cancel_sub(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Master algo orderId."),
    sub_order_id: str = typer.Option(..., "--sub-order-id", help="Child entrustId to cancel."),
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Cancel a child order belonging to a master algo order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="algo cancel-sub",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        ex = market_to_exchange_type(market)
        norm_params = {
            "exchange_type": ex,
            "order_id": order_id.strip(),
            "sub_order_id": sub_order_id.strip(),
        }
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("algo cancel-sub", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "algo cancel-sub", norm_params)
            res = client.algo.cancel_sub_order(
                exchange_type=ex,
                order_id=order_id.strip(),
                sub_order_id=sub_order_id.strip(),
            )
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "algo cancel-sub", _run)


@algo_app.command("action")
def algo_action(
    ctx: typer.Context,
    order_id: str = typer.Argument(..., help="Master algo orderId."),
    market: str = typer.Option(..., "--market", help="Market: HK|US|SH|SZ."),
    action: str = typer.Option(..., "--action", help="start|stop|suspend|resume."),
    strategy: str | None = typer.Option(None, "--strategy", help="Optional strategy type."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview and generate confirm_token."),
    yes: bool = typer.Option(False, "--yes", help="Confirm live execution."),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirm token from --dry-run."),
) -> None:
    """Start, stop, suspend, or resume a master algo order."""

    def _run(cli_ctx: CliContext) -> tuple[Any, str, bool, int | None]:
        enforce_confirmation_gate(
            cli_ctx,
            action="algo action",
            dry_run=dry_run,
            yes=yes,
            confirm=confirm,
        )
        ex = market_to_exchange_type(market)
        act_code = _norm_action(action)
        strat_code = _norm_strategy(strategy) if strategy is not None else None
        norm_params: dict[str, Any] = {
            "order_id": order_id.strip(),
            "exchange_type": ex,
            "action": act_code,
            "target_strategy": strat_code,
        }
        with cli_ctx.create_client() as client:
            if dry_run:
                preview = client.trading_service.preview_mutation("algo action", norm_params)
                return preview.model_dump(mode="json"), client.config.env, True, 1
            if confirm is not None:
                client.trading_service.verify_confirm_token(confirm, "algo action", norm_params)
            res = client.algo.action_order(
                order_id=order_id.strip(),
                exchange_type=ex,
                action=act_code,
                target_strategy=strat_code,
            )
            return res.model_dump(mode="json"), client.config.env, False, 1

    run_cli_action(ctx, "algo action", _run)


__all__ = ["algo_app"]
