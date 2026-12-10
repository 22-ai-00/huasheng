"""TCP Protobuf real-time push stream CLI commands (`huasheng stream watch`)."""

from __future__ import annotations

import contextlib
import json
import sys
from typing import Any

import typer

from huasheng.cli.output import emit_error, get_cli_context
from huasheng.constants import HQSubscribeTopicId
from huasheng.crypto import redact_secrets
from huasheng.errors import HuashengError, ValidationError
from huasheng.symbols import ResolvedSymbol, parse_symbol

stream_app = typer.Typer(name="stream", help="Stream real-time quotes, depth, ticks, and fills.")

_TOPIC_MAP: dict[str, HQSubscribeTopicId] = {
    "quote": HQSubscribeTopicId.BASIC_QOT,
    "basic_qot": HQSubscribeTopicId.BASIC_QOT,
    "orderbook": HQSubscribeTopicId.ORDER_BOOK,
    "order_book": HQSubscribeTopicId.ORDER_BOOK,
    "broker": HQSubscribeTopicId.BROKER,
    "ticker": HQSubscribeTopicId.TICKER,
}

_VALID_TOPICS = frozenset({*_TOPIC_MAP.keys(), "trade"})


def _parse_topics(raw_topics: str) -> list[str]:
    items = [t.strip().lower() for t in raw_topics.split(",") if t.strip()]
    if not items:
        raise ValidationError("At least one topic is required", code="MISSING_TOPICS")
    for item in items:
        if item not in _VALID_TOPICS:
            raise ValidationError(
                f"Unsupported stream topic '{item}'",
                code="INVALID_TOPIC",
                hint="Use comma-separated topics from: quote, orderbook, broker, ticker, trade",
            )
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def _parse_symbols_list(
    opt_symbols: list[str] | None,
    arg_symbols: list[str] | None,
) -> list[ResolvedSymbol]:
    tokens: list[str] = []
    for src in (opt_symbols or []):
        tokens.extend(part.strip() for part in src.split(",") if part.strip())
    for src in (arg_symbols or []):
        tokens.extend(part.strip() for part in src.split(",") if part.strip())
    return [parse_symbol(tok) for tok in tokens]


@stream_app.command("watch")
def stream_watch(
    ctx: typer.Context,
    topics: str = typer.Option(
        "quote",
        "--topics",
        help="Comma-separated topics: quote,orderbook,broker,ticker,trade.",
    ),
    symbols: list[str] | None = typer.Option(
        None,
        "--symbols",
        help="Canonical symbols (e.g. 00700.HK AAPL.US or 00700.HK,AAPL.US).",
    ),
    extra_symbols: list[str] | None = typer.Argument(
        None,
        hidden=True,
    ),
    max_events: int | None = typer.Option(
        None,
        "--max-events",
        help="Exit cleanly after emitting N events.",
    ),
    timeout: float | None = typer.Option(
        None,
        "--timeout",
        help="Exit cleanly after timeout seconds.",
    ),
    ready_marker: bool = typer.Option(
        False,
        "--ready-marker",
        help='Emit {"ready": true} to stderr once connected and subscribed.',
    ),
    no_unsubscribe: bool = typer.Option(
        False,
        "--no-unsubscribe",
        help="Keep subscriptions active when stream exits.",
    ),
) -> None:
    """Connect to Gateway TCP push stream and emit NDJSON events to stdout."""
    cli_ctx = get_cli_context(ctx)
    try:
        topic_list = _parse_topics(topics)
        resolved_symbols = _parse_symbols_list(symbols, extra_symbols)
        market_topics = [_TOPIC_MAP[t] for t in topic_list if t in _TOPIC_MAP]
        want_trade = "trade" in topic_list

        if market_topics and not resolved_symbols:
            raise ValidationError(
                "Market stream topics require --symbols",
                code="MISSING_SYMBOLS",
                hint="Pass --symbols 00700.HK AAPL.US (or use --topics trade)",
            )
        if max_events is not None and max_events < 0:
            raise ValidationError("--max-events must be >= 0", code="INVALID_LIMIT")
        if timeout is not None and timeout < 0:
            raise ValidationError("--timeout must be >= 0", code="INVALID_TIMEOUT")

        stream_errors: list[Exception] = []

        with cli_ctx.create_client() as client:
            push_client = client.create_push_client(on_error=stream_errors.append)
            subscribed_market_topics: list[HQSubscribeTopicId] = []
            subscribed_trade = False

            try:
                push_client.connect()

                if want_trade:
                    client.session.trade_subscribe()
                    subscribed_trade = True
                for topic_id in market_topics:
                    client.market.subscribe(topic_id, resolved_symbols)
                    subscribed_market_topics.append(topic_id)

                if ready_marker:
                    sys.stderr.write(json.dumps({"ready": True}) + "\n")
                    sys.stderr.flush()

                for event in push_client.events(max_events=max_events, timeout=timeout):
                    line_obj: dict[str, Any] = redact_secrets(event.to_dict())
                    sys.stdout.write(json.dumps(line_obj, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
            finally:
                if not no_unsubscribe:
                    for topic_id in subscribed_market_topics:
                        with contextlib.suppress(Exception):
                            client.market.unsubscribe(topic_id, resolved_symbols)
                    if subscribed_trade:
                        with contextlib.suppress(Exception):
                            client.session.trade_unsubscribe()
                push_client.close()

            if stream_errors:
                first_err = stream_errors[0]
                if isinstance(first_err, HuashengError):
                    raise first_err
    except HuashengError as exc:
        emit_error(cli_ctx, exc, command="stream watch")


__all__ = ["stream_app"]
