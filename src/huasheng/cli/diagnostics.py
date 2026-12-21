"""Shared gateway log tailing and channel-separated health diagnostics."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from huasheng.client import HuashengClient
from huasheng.constants import ExchangeType, Routes
from huasheng.errors import AuthError, GatewayError, UpstreamError

_DIAG_SENSITIVE_KV_RE = re.compile(
    r"(?i)\b(password|passwd|trade_?pin|rememberPasswordCache|private_?key|mobile"
    r"|token|encryptedKey|deviceNo|sid|sign)\b"
    r"([\"']?\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)
_DIAG_SENSITIVE_XML_RE = re.compile(
    r"(?i)(<(?:mobile|rememberPasswordCache|password|tradePin)>)"
    r"([^<]*)"
    r"(</(?:mobile|rememberPasswordCache|password|tradePin)>)"
)

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _redact_text(text: str) -> str:
    masked = _DIAG_SENSITIVE_XML_RE.sub(r"\1***\3", text)
    return _DIAG_SENSITIVE_KV_RE.sub(r"\1\2***", masked)


def read_tail_lines(
    path: Path,
    max_lines: int,
    *,
    max_bytes: int = 256 * 1024,
) -> list[str]:
    """Read up to `max_lines` trailing lines efficiently by seeking from EOF."""
    if max_lines <= 0:
        return []
    chunk_size = 64 * 1024
    with path.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        file_size = fh.tell()
        if file_size == 0:
            return []
        min_pos = max(0, file_size - max(max_bytes, chunk_size))
        pos = file_size
        chunks: list[bytes] = []
        newline_count = 0
        while pos > min_pos and newline_count <= max_lines:
            read_len = min(chunk_size, pos - min_pos)
            pos -= read_len
            fh.seek(pos)
            buf = fh.read(read_len)
            chunks.append(buf)
            newline_count += buf.count(b"\n")
        raw = b"".join(reversed(chunks))
    if pos > 0:
        first_nl = raw.find(b"\n")
        if first_nl != -1:
            raw = raw[first_nl + 1 :]
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return lines[-max_lines:]


def _find_warning_log_file(gateway_dir: Path | None) -> Path | None:
    if gateway_dir is None:
        return None
    log_dir = gateway_dir / "log"
    if not log_dir.is_dir():
        return None
    symlink_candidate = log_dir / "UNKNOWN.WARNING"
    if symlink_candidate.is_file():
        return symlink_candidate
    matching = sorted(
        log_dir.glob("*log.WARNING*.log"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return matching[0] if matching else None


def inspect_current_session_quote_push_log(
    gateway_dir: Path | None,
) -> tuple[bool | None, str | None, str | None]:
    """Inspect trailing WARNING log for current-session TCP quote-push GL status.

    Returns `(push_ok, push_reason, push_message)` where `push_ok=None` means
    no local WARNING log was available or no quote-push signal was present.
    """
    log_file = _find_warning_log_file(gateway_dir)
    if log_file is None:
        return None, None, None
    try:
        lines = read_tail_lines(log_file, max_lines=1000, max_bytes=128 * 1024)
    except OSError:
        return None, None, None
    if not lines:
        return None, None, None

    last_init_idx = -1
    for idx, line in enumerate(lines):
        if "core_init " in line:
            last_init_idx = idx
    session_lines = lines[last_init_idx:] if last_init_idx != -1 else lines

    state: tuple[bool | None, str | None, str | None] = (None, None, None)
    for line in session_lines:
        if "TCP行情推送GL数据源" in line:
            if "SendInit::cbk TCP行情推送GL数据源" in line and "quantStatus=Inited" in line:
                state = (True, None, None)
            elif "10009" in line or "login overtime or invalid" in line.lower():
                state = (False, "quote_push_auth_invalid", "10009:login overtime or invalid")
            elif "SendInit::cbk TCP行情推送GL数据源" in line and "err=" in line:
                err_part = line.split("err=", 1)[1].strip()
                snippet = _redact_text(err_part)[:160]
                state = (False, "channel_disconnected", snippet)
        elif (
            "RetryThread_worker" in line
            and "quotePushRetryStatus=Retrying" in line
            and state[1] != "quote_push_auth_invalid"
        ):
            state = (False, "channel_disconnected", "quote push channel retrying")
    return state


def probe_gateway_channels(
    client: HuashengClient,
    *,
    gateway_dir: Path | None = None,
) -> dict[str, Any]:
    """Probe local Gateway ports, trade channel, and market-data pull/push channels separately."""
    health = client.health_check()
    trade_ok = False
    trade_reason: str | None = None
    trade_message: str | None = None
    pull_ok = False
    push_ok: bool | None = None
    market_data_reason: str | None = None
    market_data_message: str | None = None

    probe_timeout = min(float(client.config.timeout), 3.0)

    if health["http_reachable"]:
        try:
            client.transport.post(
                Routes.TRADE_QUERY_MARGIN_FUND_INFO,
                {"exchangeType": ExchangeType.K.value},
                timeout=probe_timeout,
                allow_auto_login=False,
            )
            trade_ok = True
        except (AuthError, GatewayError, UpstreamError) as exc:
            trade_reason = exc.subtype
            trade_message = exc.message
            market_data_reason = exc.subtype
            market_data_message = exc.message

        if trade_ok:
            pull_error_msg: str | None = None
            try:
                client.transport.post(
                    Routes.HQ_US_OVERNIGHT_TRADE_CODES,
                    {},
                    timeout=probe_timeout,
                    allow_auto_login=False,
                )
                pull_ok = True
            except (AuthError, GatewayError, UpstreamError) as exc:
                pull_ok = False
                market_data_reason = exc.subtype
                pull_error_msg = exc.message
                market_data_message = exc.message

            log_push_ok: bool | None = None
            log_push_reason: str | None = None
            log_push_msg: str | None = None
            if client.config.host in _LOCAL_HOSTS:
                log_push_ok, log_push_reason, log_push_msg = inspect_current_session_quote_push_log(
                    gateway_dir
                )

            push_ok = log_push_ok if log_push_ok is not None else pull_ok
            if pull_ok and push_ok is False:
                market_data_reason = log_push_reason
                market_data_message = log_push_msg
            elif (
                not pull_ok
                and log_push_ok is False
                and log_push_reason == "quote_push_auth_invalid"
                and log_push_msg
            ):
                base_msg = pull_error_msg or market_data_message or "quote pull unavailable"
                market_data_message = f"{base_msg}; quote_push: {log_push_msg}"

    market_data_ok = bool(trade_ok and pull_ok and (push_ok is not False))

    return {
        "health": health,
        "logged_in": trade_ok,
        "auth_reason": trade_reason,
        "trade_channel_ok": trade_ok,
        "trade_channel_reason": trade_reason,
        "trade_channel_message": trade_message,
        "market_data_ok": market_data_ok,
        "market_data_pull_ok": pull_ok,
        "market_data_push_ok": push_ok,
        "market_data_reason": market_data_reason,
        "market_data_message": market_data_message,
        "channels": {
            "trade": {
                "ok": trade_ok,
                "reason": trade_reason,
                "message": trade_message,
            },
            "market_data": {
                "ok": market_data_ok,
                "pull_ok": pull_ok,
                "push_ok": push_ok,
                "reason": market_data_reason,
                "message": market_data_message,
            },
        },
    }


__all__ = [
    "inspect_current_session_quote_push_log",
    "probe_gateway_channels",
    "read_tail_lines",
]
