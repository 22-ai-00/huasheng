"""Black-box tests for TCP binary header + zero-protoc Protobuf push codec & TcpPushClient."""

from __future__ import annotations

import time

import pytest

from huasheng.config import HuashengConfig
from huasheng.constants import NotifyMsgType, RequestMsgType
from huasheng.errors import ConfigError, GatewayError
from huasheng.push import (
    PushEvent,
    TcpPushClient,
    decode_notify_frame,
    encode_notify_frame,
    pack_frame,
    unpack_header,
)
from tests.mock_gateway import (
    MockGateway,
    build_raw_notify_frame,
    make_sample_notify_payload,
)


@pytest.mark.parametrize(
    ("notify_type", "expected_event_type"),
    [
        (int(NotifyMsgType.TRADE_STOCK_DELIVER), "trade_deliver"),
        (int(NotifyMsgType.FUTURES_TRADE_STOCK_DELIVER), "futures_deliver"),
        (int(NotifyMsgType.ORDER_BOOK), "order_book"),
        (int(NotifyMsgType.BROKER_QUEUE), "broker_queue"),
        (int(NotifyMsgType.BASIC_QOT), "basic_qot"),
        (int(NotifyMsgType.TICKER), "ticker"),
    ],
)
def test_all_active_notify_types_roundtrip_fragmented_tcp(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    notify_type: int,
    expected_event_type: str,
) -> None:
    """Every active NotifyMsgType round-trips over fragmented TCP writes."""
    payload = make_sample_notify_payload(notify_type)
    frame = encode_notify_frame(
        notify_type,
        payload,
        notify_id=f"n-{notify_type}",
        notify_time=1796889600,
        serial_no=42,
    )

    with TcpPushClient(gateway_config, heartbeat_interval=0.0) as client:
        assert mock_gateway.wait_for_tcp_client(timeout=1.5)
        # Send fragmented in small 7-byte chunks to force partial-read buffering
        mock_gateway.send_tcp_frame(frame, chunk_size=7, chunk_delay=0.001)
        events = list(client.events(max_events=1, timeout=2.0))

    assert len(events) == 1
    ev = events[0]
    assert ev.notify_msg_type == notify_type
    assert ev.event_type == expected_event_type
    assert ev.notify_id == f"n-{notify_type}"
    assert ev.serial_no == 42
    assert isinstance(ev.data, dict)
    assert len(ev.data) > 0


def test_legacy_zero_and_unknown_notify_types_resilient(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """TrsStockDeliverMsgType=0 and unknown NotifyMsgType decode gracefully without dropping."""
    legacy_frame = build_raw_notify_frame(
        int(NotifyMsgType.TRS_STOCK_DELIVER),
        type_url="type.googleapis.com/LegacyDeliver",
        raw_value=b"\x08\x01\x12\x03ABC",
        notify_id="legacy-1",
        serial_no=1,
    )
    unknown_frame = build_raw_notify_frame(
        99999,
        type_url="type.googleapis.com/FutureUnknown",
        raw_value=b"\x10\x2a",
        notify_id="unknown-2",
        serial_no=2,
    )
    valid_frame = encode_notify_frame(
        int(NotifyMsgType.BASIC_QOT),
        make_sample_notify_payload(int(NotifyMsgType.BASIC_QOT)),
        notify_id="qot-3",
        serial_no=3,
    )

    with TcpPushClient(gateway_config, heartbeat_interval=0.0) as client:
        assert mock_gateway.wait_for_tcp_client(timeout=1.5)
        mock_gateway.send_tcp_frame(legacy_frame + unknown_frame + valid_frame, chunk_size=13)
        events = list(client.events(max_events=3, timeout=2.0))

    assert [e.event_type for e in events] == ["legacy_deliver", "unknown", "basic_qot"]
    assert events[0].data["ignored"] is True
    assert events[1].notify_msg_type == 99999
    assert events[2].data["basicQot"]["lastPrice"] == 401.2


def test_push_signature_verification_valid_and_tampered(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """verify_push_signature=True accepts valid SHA1WithRSA frames and rejects tampered ones."""
    # Missing platform_public_key must fail fast
    with pytest.raises(ConfigError):
        TcpPushClient(gateway_config, verify_push_signature=True, platform_public_key=None)

    signed_frame = encode_notify_frame(
        int(NotifyMsgType.TICKER),
        make_sample_notify_payload(int(NotifyMsgType.TICKER)),
        notify_id="signed-1",
        serial_no=10,
        sign_fn=mock_gateway.sign_body,
    )
    # Tamper one byte inside protobuf body while keeping original RSA signature
    header = unpack_header(signed_frame[:151])
    orig_body = signed_frame[151:]
    tampered_body = orig_body[:-1] + bytes([orig_body[-1] ^ 0xFF])
    tampered_frame = pack_frame(
        int(RequestMsgType.NOTIFY),
        tampered_body,
        serial_no=11,
        body_sha1=header.body_sha1,
    )

    # Unit-level decode_notify_frame verification
    decoded = decode_notify_frame(
        signed_frame,
        verify_signature=True,
        platform_public_key=mock_gateway.rsa_public_key_pem,
    )
    assert decoded.notify_id == "signed-1"
    with pytest.raises(GatewayError) as sig_exc:
        decode_notify_frame(
            tampered_frame,
            verify_signature=True,
            platform_public_key=mock_gateway.rsa_public_key_pem,
        )
    assert sig_exc.value.subtype == "invalid_signature"

    # Live TcpPushClient verification: tampered frame dropped + on_error invoked, valid accepted
    errors: list[Exception] = []
    received: list[PushEvent] = []
    cfg = gateway_config.model_copy(
        update={
            "verify_push_signature": True,
            "platform_public_key": mock_gateway.rsa_public_key_pem,
        }
    )

    with TcpPushClient(
        cfg,
        heartbeat_interval=0.0,
        on_event=received.append,
        on_error=errors.append,
    ) as client:
        assert mock_gateway.wait_for_tcp_client(timeout=1.5)
        mock_gateway.send_tcp_frame(tampered_frame + signed_frame)
        events = list(client.events(max_events=1, timeout=2.0))

    assert len(events) == 1
    assert events[0].notify_id == "signed-1"
    assert len(received) == 1
    assert any(
        isinstance(err, GatewayError) and err.subtype == "invalid_signature" for err in errors
    )


def test_heartbeat_and_clean_close(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    """TcpPushClient sends HeartBeat frames and closes threads/socket cleanly."""
    with TcpPushClient(gateway_config, heartbeat_interval=0.05) as client:
        assert client.is_connected is True
        assert mock_gateway.wait_for_tcp_client(timeout=1.5)
        client.send_heartbeat()
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and len(mock_gateway.received_tcp_frames) < 2:
            time.sleep(0.02)

    assert client.is_connected is False
    assert len(mock_gateway.received_tcp_frames) >= 2
    assert all(
        msg_type == int(RequestMsgType.HEART_BEAT)
        for msg_type, _, _ in mock_gateway.received_tcp_frames
    )


def test_malformed_header_magic_rejected() -> None:
    bad_frame = b"XX" + b"\x00" * 149
    with pytest.raises(GatewayError) as exc_info:
        unpack_header(bad_frame)
    assert exc_info.value.subtype == "invalid_frame_header"
