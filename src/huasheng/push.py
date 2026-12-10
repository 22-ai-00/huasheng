"""Zero-protoc TCP Binary + Protobuf push stream client & codec for HSOpenAPIGateway."""

from __future__ import annotations

import base64
import contextlib
import queue
import socket
import struct
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, cast

from google.protobuf import any_pb2, descriptor_pb2, descriptor_pool, json_format, message_factory
from google.protobuf.message import DecodeError, Message

from huasheng.config import HuashengConfig
from huasheng.constants import (
    MAX_TCP_BODY_LEN,
    TCP_HEADER_FLAG,
    TCP_HEADER_FMT,
    TCP_HEADER_SIZE,
    NotifyMsgType,
    RequestMsgType,
)
from huasheng.crypto import verify_rsa_sha1_signature
from huasheng.errors import ConfigError, GatewayError

_HEADER_STRUCT = struct.Struct(TCP_HEADER_FMT)
_TYPE_URL_PREFIX = "type.googleapis.com/"

_FDP = descriptor_pb2.FieldDescriptorProto
_SYNTAX = "proto3"


def _field(
    name: str,
    number: int,
    field_type: int,
    *,
    label: int = _FDP.LABEL_OPTIONAL,
    type_name: str | None = None,
) -> descriptor_pb2.FieldDescriptorProto:
    kw: dict[str, Any] = {
        "name": name,
        "number": number,
        "label": label,
        "type": field_type,
    }
    if type_name is not None:
        kw["type_name"] = type_name
    return descriptor_pb2.FieldDescriptorProto(**kw)


def _msg(
    name: str,
    fields: list[descriptor_pb2.FieldDescriptorProto],
) -> descriptor_pb2.DescriptorProto:
    return descriptor_pb2.DescriptorProto(name=name, field=fields)


def _build_descriptor_pool() -> descriptor_pool.DescriptorPool:
    """Build dedicated DescriptorPool programmatically matching Huasheng PB v2.2.0."""
    pool = descriptor_pool.DescriptorPool()

    # Register google/protobuf/any.proto into dedicated pool
    any_file = descriptor_pb2.FileDescriptorProto()
    any_pb2.DESCRIPTOR.CopyToProto(any_file)
    pool.AddSerializedFile(any_file.SerializeToString())

    files: list[descriptor_pb2.FileDescriptorProto] = []

    # 1. common/constant/NotifyMsgType.proto
    notify_enum = descriptor_pb2.EnumDescriptorProto(
        name="NotifyMsgType",
        value=[
            descriptor_pb2.EnumValueDescriptorProto(name="TrsStockDeliverMsgType", number=0),
            descriptor_pb2.EnumValueDescriptorProto(name="TradeStockDeliverMsgType", number=1),
            descriptor_pb2.EnumValueDescriptorProto(
                name="FuturesTradeStockDeliverMsgType", number=2
            ),
            descriptor_pb2.EnumValueDescriptorProto(name="OrderBookNotifyMsgType", number=20001),
            descriptor_pb2.EnumValueDescriptorProto(
                name="BrokerQueueNotifyMsgType", number=20002
            ),
            descriptor_pb2.EnumValueDescriptorProto(name="BasicQotNotifyMsgType", number=20003),
            descriptor_pb2.EnumValueDescriptorProto(name="TickerNotifyMsgType", number=20004),
        ],
    )
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="common/constant/NotifyMsgType.proto",
            syntax=_SYNTAX,
            enum_type=[notify_enum],
        )
    )

    # 2. common/msg/HeartBeat.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="common/msg/HeartBeat.proto",
            syntax=_SYNTAX,
            message_type=[_msg("HeartBeat", [])],
        )
    )

    # 3. common/msg/Notify.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="common/msg/Notify.proto",
            syntax=_SYNTAX,
            dependency=["google/protobuf/any.proto", "common/constant/NotifyMsgType.proto"],
            message_type=[
                _msg(
                    "PBNotify",
                    [
                        _field(
                            "notifyMsgType",
                            1,
                            _FDP.TYPE_ENUM,
                            type_name=".NotifyMsgType",
                        ),
                        _field("notifyId", 2, _FDP.TYPE_STRING),
                        _field("notifyTime", 3, _FDP.TYPE_UINT64),
                        _field(
                            "payload",
                            4,
                            _FDP.TYPE_MESSAGE,
                            type_name=".google.protobuf.Any",
                        ),
                    ],
                )
            ],
        )
    )

    # 4. hq/dto/Security.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/Security.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "Security",
                    [
                        _field("dataType", 1, _FDP.TYPE_INT32),
                        _field("code", 2, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    # 5. hq/dto/FutureBasicQotExData.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/FutureBasicQotExData.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "FutureBasicQotExData",
                    [
                        _field("expiryDate", 1, _FDP.TYPE_STRING),
                        _field("expiryDateDistance", 2, _FDP.TYPE_INT32),
                        _field("preSettle", 3, _FDP.TYPE_STRING),
                        _field("openInterest", 4, _FDP.TYPE_STRING),
                        _field("preOpenInterest", 5, _FDP.TYPE_STRING),
                        _field("dailyIncrement", 6, _FDP.TYPE_STRING),
                        _field("multiplier", 7, _FDP.TYPE_STRING),
                        _field("mainContractCode", 8, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    # 6. hq/dto/OptionBasicQotExData.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/OptionBasicQotExData.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "OptionBasicQotExData",
                    [
                        _field("strikePrice", 1, _FDP.TYPE_STRING),
                        _field("openInterest", 2, _FDP.TYPE_STRING),
                        _field("expireDate", 3, _FDP.TYPE_STRING),
                        _field("premium", 4, _FDP.TYPE_STRING),
                        _field("intrinsicValue", 5, _FDP.TYPE_STRING),
                        _field("dueDate", 6, _FDP.TYPE_STRING),
                        _field("iv", 7, _FDP.TYPE_STRING),
                        _field("timeValue", 8, _FDP.TYPE_STRING),
                        _field("actualLeverage", 9, _FDP.TYPE_STRING),
                        _field("delta", 10, _FDP.TYPE_STRING),
                        _field("gamma", 11, _FDP.TYPE_STRING),
                        _field("vega", 12, _FDP.TYPE_STRING),
                        _field("theta", 13, _FDP.TYPE_STRING),
                        _field("rho", 14, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    # 7. hq/dto/BasicQot.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/BasicQot.proto",
            syntax=_SYNTAX,
            dependency=[
                "hq/dto/Security.proto",
                "hq/dto/FutureBasicQotExData.proto",
                "hq/dto/OptionBasicQotExData.proto",
            ],
            message_type=[
                _msg(
                    "BasicQot",
                    [
                        _field("security", 1, _FDP.TYPE_MESSAGE, type_name=".Security"),
                        _field("isSuspended", 2, _FDP.TYPE_BOOL),
                        _field("openPrice", 3, _FDP.TYPE_DOUBLE),
                        _field("highPrice", 4, _FDP.TYPE_DOUBLE),
                        _field("lowPrice", 5, _FDP.TYPE_DOUBLE),
                        _field("lastPrice", 6, _FDP.TYPE_DOUBLE),
                        _field("lastClosePrice", 7, _FDP.TYPE_DOUBLE),
                        _field("priceSpread", 8, _FDP.TYPE_DOUBLE),
                        _field("volume", 9, _FDP.TYPE_INT64),
                        _field("turnover", 10, _FDP.TYPE_DOUBLE),
                        _field("turnoverRate", 11, _FDP.TYPE_DOUBLE),
                        _field("amplitude", 12, _FDP.TYPE_DOUBLE),
                        _field("secStatus", 13, _FDP.TYPE_INT32),
                        _field("listTime", 14, _FDP.TYPE_STRING),
                        _field(
                            "futureExData",
                            15,
                            _FDP.TYPE_MESSAGE,
                            type_name=".FutureBasicQotExData",
                        ),
                        _field(
                            "optionExData",
                            16,
                            _FDP.TYPE_MESSAGE,
                            type_name=".OptionBasicQotExData",
                        ),
                        _field("lotSize", 17, _FDP.TYPE_INT32),
                        _field("tradeTime", 18, _FDP.TYPE_STRING),
                        _field("marketTime", 19, _FDP.TYPE_STRING),
                        _field("stockStatus", 20, _FDP.TYPE_STRING),
                        _field("volumeStr", 21, _FDP.TYPE_STRING),
                        _field("mktTmType", 22, _FDP.TYPE_INT32),
                    ],
                )
            ],
        )
    )

    # 8. hq/dto/OrderBook.proto (preserving exact official field spelling)
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/OrderBook.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "OrderBook",
                    [
                        _field("level", 1, _FDP.TYPE_INT32),
                        _field("price", 2, _FDP.TYPE_DOUBLE),
                        _field("volume", 3, _FDP.TYPE_INT64),
                        _field("orederCount", 4, _FDP.TYPE_INT32),
                        _field("brokeId", 5, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    # 9. hq/dto/Broker.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/Broker.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "Broker",
                    [
                        _field("level", 1, _FDP.TYPE_INT32),
                        _field("item", 2, _FDP.TYPE_STRING),
                        _field("type", 3, _FDP.TYPE_INT32),
                        _field("name", 4, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    # 10. hq/dto/Ticker.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/Ticker.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "Ticker",
                    [
                        _field("time", 1, _FDP.TYPE_STRING),
                        _field("side", 2, _FDP.TYPE_INT32),
                        _field("price", 3, _FDP.TYPE_DOUBLE),
                        _field("volume", 4, _FDP.TYPE_INT64),
                        _field("turnover", 5, _FDP.TYPE_DOUBLE),
                        _field("type", 6, _FDP.TYPE_INT32),
                        _field("timestamp", 7, _FDP.TYPE_INT64),
                        _field("mktTmType", 8, _FDP.TYPE_INT32),
                    ],
                )
            ],
        )
    )

    # 11. hq/dto/TimeShare.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/TimeShare.proto",
            syntax=_SYNTAX,
            dependency=["hq/dto/Security.proto"],
            message_type=[
                _msg(
                    "TimeShare",
                    [
                        _field("time", 1, _FDP.TYPE_STRING),
                        _field("price", 2, _FDP.TYPE_DOUBLE),
                        _field("lastClosePrice", 3, _FDP.TYPE_DOUBLE),
                        _field("avgPrice", 4, _FDP.TYPE_DOUBLE),
                        _field("volume", 5, _FDP.TYPE_INT64),
                        _field("turnover", 6, _FDP.TYPE_DOUBLE),
                    ],
                )
            ],
        )
    )

    # 12. hq/dto/KLine.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/dto/KLine.proto",
            syntax=_SYNTAX,
            dependency=["hq/dto/Security.proto"],
            message_type=[
                _msg(
                    "KLine",
                    [
                        _field("date", 1, _FDP.TYPE_STRING),
                        _field("highPrice", 2, _FDP.TYPE_DOUBLE),
                        _field("openPrice", 3, _FDP.TYPE_DOUBLE),
                        _field("lowPrice", 4, _FDP.TYPE_DOUBLE),
                        _field("closePrice", 5, _FDP.TYPE_DOUBLE),
                        _field("lastClosePrice", 6, _FDP.TYPE_DOUBLE),
                        _field("volume", 7, _FDP.TYPE_INT64),
                        _field("turnover", 8, _FDP.TYPE_DOUBLE),
                        _field("timestamp", 9, _FDP.TYPE_INT64),
                        _field("time", 10, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    # 13. hq/notify/BasicQotNotify.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/notify/BasicQotNotify.proto",
            syntax=_SYNTAX,
            dependency=["hq/dto/Security.proto", "hq/dto/BasicQot.proto"],
            message_type=[
                _msg(
                    "BasicQotNotify",
                    [
                        _field("security", 1, _FDP.TYPE_MESSAGE, type_name=".Security"),
                        _field("basicQot", 2, _FDP.TYPE_MESSAGE, type_name=".BasicQot"),
                    ],
                )
            ],
        )
    )

    # 14. hq/notify/OrderBookFullNotify.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/notify/OrderBookFullNotify.proto",
            syntax=_SYNTAX,
            dependency=["hq/dto/Security.proto", "hq/dto/OrderBook.proto"],
            message_type=[
                _msg(
                    "OrderBookFullNotify",
                    [
                        _field("security", 1, _FDP.TYPE_MESSAGE, type_name=".Security"),
                        _field("side", 2, _FDP.TYPE_INT32),
                        _field(
                            "orderBookList",
                            3,
                            _FDP.TYPE_MESSAGE,
                            label=_FDP.LABEL_REPEATED,
                            type_name=".OrderBook",
                        ),
                        _field("mktTmType", 4, _FDP.TYPE_INT32),
                    ],
                )
            ],
        )
    )

    # 15. hq/notify/BrokerNotify.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/notify/BrokerNotify.proto",
            syntax=_SYNTAX,
            dependency=["hq/dto/Security.proto", "hq/dto/Broker.proto"],
            message_type=[
                _msg(
                    "BrokerNotify",
                    [
                        _field("security", 1, _FDP.TYPE_MESSAGE, type_name=".Security"),
                        _field("side", 2, _FDP.TYPE_INT32),
                        _field(
                            "brokerList",
                            3,
                            _FDP.TYPE_MESSAGE,
                            label=_FDP.LABEL_REPEATED,
                            type_name=".Broker",
                        ),
                    ],
                )
            ],
        )
    )

    # 16. hq/notify/TickerNotify.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="hq/notify/TickerNotify.proto",
            syntax=_SYNTAX,
            dependency=["hq/dto/Security.proto", "hq/dto/Ticker.proto"],
            message_type=[
                _msg(
                    "TickerNotify",
                    [
                        _field("security", 1, _FDP.TYPE_MESSAGE, type_name=".Security"),
                        _field("ticker", 2, _FDP.TYPE_MESSAGE, type_name=".Ticker"),
                    ],
                )
            ],
        )
    )

    # 17. trade/notify/TradeStockDeliverNotify.proto
    files.append(
        descriptor_pb2.FileDescriptorProto(
            name="trade/notify/TradeStockDeliverNotify.proto",
            syntax=_SYNTAX,
            message_type=[
                _msg(
                    "TradeStockDeliverNotify",
                    [
                        _field("fundAccount", 1, _FDP.TYPE_STRING),
                        _field("stockCode", 2, _FDP.TYPE_STRING),
                        _field("stockName", 3, _FDP.TYPE_STRING),
                        _field("entrustBs", 4, _FDP.TYPE_STRING),
                        _field("businessPrice", 5, _FDP.TYPE_STRING),
                        _field("businessAmount", 6, _FDP.TYPE_STRING),
                        _field("businessDate", 7, _FDP.TYPE_STRING),
                        _field("businessTime", 8, _FDP.TYPE_STRING),
                        _field("exchangeType", 9, _FDP.TYPE_STRING),
                        _field("entrustStatus", 10, _FDP.TYPE_STRING),
                        _field("clientId", 11, _FDP.TYPE_STRING),
                        _field("entrustNo", 12, _FDP.TYPE_STRING),
                        _field("sumBusinessAmount", 13, _FDP.TYPE_STRING),
                        _field("sumBusinessBalance", 14, _FDP.TYPE_STRING),
                        _field("originalAmount", 15, _FDP.TYPE_STRING),
                        _field("originalPrice", 16, _FDP.TYPE_STRING),
                        _field("leftAmount", 17, _FDP.TYPE_STRING),
                        _field("entrustPrice", 18, _FDP.TYPE_STRING),
                        _field("entrustAmount", 19, _FDP.TYPE_STRING),
                        _field("recordNo", 20, _FDP.TYPE_STRING),
                        _field("remark", 21, _FDP.TYPE_STRING),
                        _field("matchNo", 22, _FDP.TYPE_STRING),
                    ],
                )
            ],
        )
    )

    for fdp in files:
        pool.AddSerializedFile(fdp.SerializeToString())

    return pool


PROTO_POOL = _build_descriptor_pool()


def _msg_cls(full_name: str) -> type[Message]:
    desc = PROTO_POOL.FindMessageTypeByName(full_name)
    return cast(type[Message], message_factory.GetMessageClass(desc))


HeartBeatMsg = _msg_cls("HeartBeat")
PBNotifyMsg = _msg_cls("PBNotify")
SecurityMsg = _msg_cls("Security")
FutureBasicQotExDataMsg = _msg_cls("FutureBasicQotExData")
OptionBasicQotExDataMsg = _msg_cls("OptionBasicQotExData")
BasicQotMsg = _msg_cls("BasicQot")
OrderBookMsg = _msg_cls("OrderBook")
BrokerMsg = _msg_cls("Broker")
TickerMsg = _msg_cls("Ticker")
TimeShareMsg = _msg_cls("TimeShare")
KLineMsg = _msg_cls("KLine")
BasicQotNotifyMsg = _msg_cls("BasicQotNotify")
OrderBookFullNotifyMsg = _msg_cls("OrderBookFullNotify")
BrokerNotifyMsg = _msg_cls("BrokerNotify")
TickerNotifyMsg = _msg_cls("TickerNotify")
TradeStockDeliverNotifyMsg = _msg_cls("TradeStockDeliverNotify")

_NOTIFY_TYPE_MAP: dict[int, tuple[str, type[Message]]] = {
    int(NotifyMsgType.TRADE_STOCK_DELIVER): ("trade_deliver", TradeStockDeliverNotifyMsg),
    int(NotifyMsgType.FUTURES_TRADE_STOCK_DELIVER): (
        "futures_deliver",
        TradeStockDeliverNotifyMsg,
    ),
    int(NotifyMsgType.ORDER_BOOK): ("order_book", OrderBookFullNotifyMsg),
    int(NotifyMsgType.BROKER_QUEUE): ("broker_queue", BrokerNotifyMsg),
    int(NotifyMsgType.BASIC_QOT): ("basic_qot", BasicQotNotifyMsg),
    int(NotifyMsgType.TICKER): ("ticker", TickerNotifyMsg),
}


@dataclass(frozen=True, slots=True)
class FrameHeader:
    """Decoded 151-byte Huasheng TCP protocol header."""

    sz_header_flag: bytes
    msg_type: int
    proto_fmt_type: int
    proto_ver: int
    serial_no: int
    body_len: int
    body_sha1: bytes
    compress_algorithm: int
    reserved: int


@dataclass(frozen=True, slots=True)
class PushEvent:
    """Normalized decoded push event emitted by TcpPushClient."""

    notify_msg_type: int
    notify_id: str
    notify_time: int
    event_type: str
    data: dict[str, Any] = field(default_factory=dict)
    serial_no: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "notify_msg_type": self.notify_msg_type,
            "notify_id": self.notify_id,
            "notify_time": self.notify_time,
            "event_type": self.event_type,
            "serial_no": self.serial_no,
            "data": self.data,
        }


def pack_frame(
    msg_type: int,
    body: bytes,
    *,
    serial_no: int = 1,
    body_sha1: bytes = b"",
    proto_fmt_type: int = 0,
    proto_ver: int = 0,
    compress_algorithm: int = 0,
    reserved: int = 0,
) -> bytes:
    """Encode a 151-byte header + Protobuf body frame."""
    if len(body) > MAX_TCP_BODY_LEN:
        raise GatewayError(f"Frame body length {len(body)} exceeds max {MAX_TCP_BODY_LEN}")
    sha_field = body_sha1.ljust(128, b"\x00")[:128]
    header = _HEADER_STRUCT.pack(
        TCP_HEADER_FLAG,
        int(msg_type),
        int(proto_fmt_type),
        int(proto_ver),
        int(serial_no) & 0xFFFFFFFF,
        len(body),
        sha_field,
        int(compress_algorithm),
        int(reserved),
    )
    return header + body


def unpack_header(header_bytes: bytes) -> FrameHeader:
    """Decode and validate a 151-byte Huasheng TCP frame header."""
    if len(header_bytes) != TCP_HEADER_SIZE:
        raise GatewayError(
            f"Invalid TCP header size {len(header_bytes)} (expected {TCP_HEADER_SIZE})",
            subtype="invalid_frame_header",
        )
    (
        flag,
        msg_type,
        proto_fmt_type,
        proto_ver,
        serial_no,
        body_len,
        body_sha1,
        compress_algorithm,
        reserved,
    ) = _HEADER_STRUCT.unpack(header_bytes)

    if flag != TCP_HEADER_FLAG:
        raise GatewayError(
            f"Invalid TCP header magic flag {flag!r} (expected b'HS')",
            subtype="invalid_frame_header",
        )
    if proto_fmt_type != 0:
        raise GatewayError(
            f"Unsupported protoFmtType {proto_fmt_type} (expected 0)",
            subtype="unsupported_proto_format",
        )
    if compress_algorithm != 0:
        raise GatewayError(
            f"Unsupported compressAlgorithm {compress_algorithm} (expected 0)",
            subtype="unsupported_compression",
        )
    if body_len > MAX_TCP_BODY_LEN:
        raise GatewayError(
            f"Frame bodyLen {body_len} exceeds safety bound {MAX_TCP_BODY_LEN}",
            subtype="frame_too_large",
        )
    return FrameHeader(
        sz_header_flag=flag,
        msg_type=int(msg_type),
        proto_fmt_type=int(proto_fmt_type),
        proto_ver=int(proto_ver),
        serial_no=int(serial_no),
        body_len=int(body_len),
        body_sha1=bytes(body_sha1),
        compress_algorithm=int(compress_algorithm),
        reserved=int(reserved),
    )


def unpack_frame(frame_bytes: bytes) -> tuple[FrameHeader, bytes]:
    """Unpack a complete single frame (151-byte header + body)."""
    if len(frame_bytes) < TCP_HEADER_SIZE:
        raise GatewayError("Incomplete TCP frame", subtype="incomplete_frame")
    header = unpack_header(frame_bytes[:TCP_HEADER_SIZE])
    expected_len = TCP_HEADER_SIZE + header.body_len
    if len(frame_bytes) < expected_len:
        raise GatewayError(
            f"Incomplete TCP frame body: got {len(frame_bytes) - TCP_HEADER_SIZE}, "
            f"expected {header.body_len}",
            subtype="incomplete_frame",
        )
    return header, frame_bytes[TCP_HEADER_SIZE:expected_len]


def encode_notify_frame(
    notify_msg_type: int,
    payload_msg: Message,
    *,
    notify_id: str = "",
    notify_time: int = 0,
    serial_no: int = 1,
    body_sha1: bytes = b"",
    sign_fn: Callable[[bytes], bytes] | None = None,
) -> bytes:
    """Build a complete PBNotify TCP frame for a typed payload message."""
    pb_notify = PBNotifyMsg()
    pb_notify.notifyMsgType = int(notify_msg_type)
    pb_notify.notifyId = notify_id
    pb_notify.notifyTime = int(notify_time)
    pb_notify.payload.type_url = f"{_TYPE_URL_PREFIX}{payload_msg.DESCRIPTOR.full_name}"
    pb_notify.payload.value = payload_msg.SerializeToString()

    body = pb_notify.SerializeToString()
    sig = sign_fn(body) if sign_fn is not None else body_sha1
    return pack_frame(
        int(RequestMsgType.NOTIFY),
        body,
        serial_no=serial_no,
        body_sha1=sig,
    )


def _message_to_dict(msg: Message) -> dict[str, Any]:
    result = json_format.MessageToDict(
        msg,
        preserving_proto_field_name=True,
        always_print_fields_with_no_presence=False,
    )
    return cast(dict[str, Any], result)


def decode_notify_message(body_bytes: bytes, *, serial_no: int = 0) -> PushEvent:
    """Decode PBNotify raw protobuf body bytes into a PushEvent."""
    pb_notify = PBNotifyMsg()
    try:
        pb_notify.ParseFromString(body_bytes)
    except DecodeError as exc:
        raise GatewayError(
            f"Failed to parse PBNotify protobuf payload: {exc}",
            subtype="protobuf_decode_error",
        ) from exc

    msg_type_int = int(pb_notify.notifyMsgType)
    notify_id = str(pb_notify.notifyId)
    notify_time = int(pb_notify.notifyTime)

    if msg_type_int == int(NotifyMsgType.TRS_STOCK_DELIVER):
        return PushEvent(
            notify_msg_type=msg_type_int,
            notify_id=notify_id,
            notify_time=notify_time,
            event_type="legacy_deliver",
            data={
                "ignored": True,
                "type_url": pb_notify.payload.type_url,
                "raw_b64": base64.b64encode(pb_notify.payload.value).decode("ascii"),
            },
            serial_no=serial_no,
        )

    mapping = _NOTIFY_TYPE_MAP.get(msg_type_int)
    if mapping is None:
        return PushEvent(
            notify_msg_type=msg_type_int,
            notify_id=notify_id,
            notify_time=notify_time,
            event_type="unknown",
            data={
                "type_url": pb_notify.payload.type_url,
                "raw_b64": base64.b64encode(pb_notify.payload.value).decode("ascii"),
            },
            serial_no=serial_no,
        )

    event_type, msg_cls = mapping
    payload_obj = msg_cls()
    expected_name = msg_cls.DESCRIPTOR.full_name
    type_url = pb_notify.payload.type_url
    if type_url and not type_url.endswith(f"/{expected_name}"):
        return PushEvent(
            notify_msg_type=msg_type_int,
            notify_id=notify_id,
            notify_time=notify_time,
            event_type="unknown",
            data={
                "type_url": type_url,
                "raw_b64": base64.b64encode(pb_notify.payload.value).decode("ascii"),
            },
            serial_no=serial_no,
        )

    try:
        payload_obj.ParseFromString(pb_notify.payload.value)
    except DecodeError as exc:
        raise GatewayError(
            f"Failed to decode {expected_name} payload: {exc}",
            subtype="protobuf_decode_error",
        ) from exc

    return PushEvent(
        notify_msg_type=msg_type_int,
        notify_id=notify_id,
        notify_time=notify_time,
        event_type=event_type,
        data=_message_to_dict(payload_obj),
        serial_no=serial_no,
    )


def decode_notify_frame(
    frame_bytes: bytes,
    *,
    verify_signature: bool = False,
    platform_public_key: str | bytes | None = None,
) -> PushEvent:
    """Decode a single complete notify frame with optional SHA1WithRSA verification."""
    header, body = unpack_frame(frame_bytes)
    if verify_signature:
        if not platform_public_key:
            raise ConfigError(
                "verify_push_signature=True requires platform_public_key to be configured"
            )
        if not verify_rsa_sha1_signature(body, header.body_sha1, platform_public_key):
            raise GatewayError(
                "Push frame failed SHA1WithRSA signature verification",
                subtype="invalid_signature",
            )
    return decode_notify_message(body, serial_no=header.serial_no)


class TcpPushClient:
    """Buffered TCP Protobuf push stream client for HSOpenAPIGateway."""

    def __init__(
        self,
        config: HuashengConfig | None = None,
        *,
        on_event: Callable[[PushEvent], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        max_queue_size: int = 10000,
        heartbeat_interval: float = 10.0,
        verify_push_signature: bool | None = None,
        platform_public_key: str | None = None,
    ) -> None:
        self.config = config or HuashengConfig.load()
        self.on_event = on_event
        self.on_error = on_error
        self.heartbeat_interval = heartbeat_interval
        self.verify_push_signature = (
            self.config.verify_push_signature
            if verify_push_signature is None
            else verify_push_signature
        )
        self.platform_public_key = (
            platform_public_key
            if platform_public_key is not None
            else self.config.platform_public_key
        )
        if self.verify_push_signature and not self.platform_public_key:
            raise ConfigError(
                "verify_push_signature=True requires platform_public_key to be configured"
            )

        self._events: queue.Queue[PushEvent] = queue.Queue(maxsize=max_queue_size)
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._reader_thread: threading.Thread | None = None
        self._heartbeat_thread: threading.Thread | None = None
        self._send_lock = threading.Lock()
        self._serial_no = 1
        self._buffer = bytearray()

    @property
    def is_connected(self) -> bool:
        return self._sock is not None and not self._stop_event.is_set()

    def connect(self) -> None:
        """Connect to Gateway TCP push port and start background reader/heartbeat threads."""
        if self._sock is not None:
            return
        self._stop_event.clear()
        try:
            sock = socket.create_connection(
                (self.config.host, self.config.tcp_port),
                timeout=self.config.timeout,
            )
            sock.settimeout(0.2)
        except OSError as exc:
            raise GatewayError(
                f"Failed to connect to TCP push server {self.config.host}:{self.config.tcp_port}: "
                f"{exc}",
                subtype="tcp_connect_failed",
                hint="Verify HSOpenAPIGateway is running and tcp_port matches config.xml",
            ) from exc

        self._sock = sock
        self._reader_thread = threading.Thread(
            target=self._read_loop,
            name="huasheng-tcp-reader",
            daemon=True,
        )
        self._reader_thread.start()

        if self.heartbeat_interval > 0:
            self._heartbeat_thread = threading.Thread(
                target=self._heartbeat_loop,
                name="huasheng-tcp-heartbeat",
                daemon=True,
            )
            self._heartbeat_thread.start()

    def _next_serial(self) -> int:
        with self._send_lock:
            current = self._serial_no
            self._serial_no = 1 if self._serial_no >= 0xFFFFFFFF else self._serial_no + 1
            return current

    def send_heartbeat(self) -> int:
        """Send a HeartBeat frame (`msgType=0`) over the active TCP socket."""
        sock = self._sock
        if sock is None:
            raise GatewayError("TCP push client is not connected", subtype="not_connected")
        serial = self._next_serial()
        frame = pack_frame(
            int(RequestMsgType.HEART_BEAT),
            HeartBeatMsg().SerializeToString(),
            serial_no=serial,
        )
        with self._send_lock:
            try:
                sock.sendall(frame)
            except OSError as exc:
                raise GatewayError(f"Failed to send TCP heartbeat: {exc}") from exc
        return len(frame)

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.wait(self.heartbeat_interval):
            if self._sock is None:
                break
            try:
                self.send_heartbeat()
            except Exception as exc:
                if self.on_error is not None:
                    self.on_error(exc)
                break

    def _emit_error(self, exc: Exception) -> None:
        if self.on_error is not None:
            self.on_error(exc)

    def _enqueue_event(self, event: PushEvent) -> None:
        if self._events.full():
            with contextlib.suppress(queue.Empty):
                self._events.get_nowait()
        with contextlib.suppress(queue.Full):
            self._events.put_nowait(event)
        if self.on_event is not None:
            self.on_event(event)

    def _process_buffer(self) -> None:
        while len(self._buffer) >= TCP_HEADER_SIZE:
            header = unpack_header(bytes(self._buffer[:TCP_HEADER_SIZE]))
            total_len = TCP_HEADER_SIZE + header.body_len
            if len(self._buffer) < total_len:
                return
            body = bytes(self._buffer[TCP_HEADER_SIZE:total_len])
            del self._buffer[:total_len]

            if header.msg_type == int(RequestMsgType.HEART_BEAT) or header.body_len == 0:
                continue

            if self.verify_push_signature:
                assert self.platform_public_key is not None
                if not verify_rsa_sha1_signature(
                    body, header.body_sha1, self.platform_public_key
                ):
                    self._emit_error(
                        GatewayError(
                            "Dropped push frame with invalid SHA1WithRSA signature",
                            subtype="invalid_signature",
                            details={"serial_no": header.serial_no},
                        )
                    )
                    continue

            if header.msg_type == int(RequestMsgType.NOTIFY):
                event = decode_notify_message(body, serial_no=header.serial_no)
                self._enqueue_event(event)

    def _read_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                chunk = sock.recv(65536)
            except TimeoutError:
                continue
            except OSError as exc:
                if not self._stop_event.is_set():
                    self._emit_error(GatewayError(f"TCP push socket error: {exc}"))
                break

            if not chunk:
                break

            self._buffer.extend(chunk)
            try:
                self._process_buffer()
            except Exception as exc:
                self._emit_error(exc)
                break

        self._stop_event.set()

    def next_event(self, timeout: float | None = None) -> PushEvent | None:
        """Pop the next decoded PushEvent from the bounded queue, or None on timeout."""
        try:
            return self._events.get(timeout=timeout)
        except queue.Empty:
            return None

    def events(
        self,
        *,
        max_events: int | None = None,
        timeout: float | None = None,
    ) -> Iterator[PushEvent]:
        """Yield PushEvents until max_events reached, timeout elapsed, or closed."""
        yielded = 0
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if max_events is not None and yielded >= max_events:
                return
            remaining = 0.2
            if deadline is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                remaining = min(0.2, left)

            event = self.next_event(timeout=remaining)
            if event is not None:
                yielded += 1
                yield event
                continue

            if self._stop_event.is_set() and self._events.empty():
                return

    def close(self) -> None:
        """Gracefully shut down socket and reader/heartbeat threads."""
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()
        if (
            self._reader_thread is not None
            and self._reader_thread is not threading.current_thread()
        ):
            self._reader_thread.join(timeout=1.0)
        self._reader_thread = None
        if (
            self._heartbeat_thread is not None
            and self._heartbeat_thread is not threading.current_thread()
        ):
            self._heartbeat_thread.join(timeout=1.0)
        self._heartbeat_thread = None

    def __enter__(self) -> TcpPushClient:
        self.connect()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


__all__ = [
    "BasicQotMsg",
    "BasicQotNotifyMsg",
    "BrokerMsg",
    "BrokerNotifyMsg",
    "FrameHeader",
    "FutureBasicQotExDataMsg",
    "HeartBeatMsg",
    "KLineMsg",
    "OptionBasicQotExDataMsg",
    "OrderBookFullNotifyMsg",
    "OrderBookMsg",
    "PBNotifyMsg",
    "PROTO_POOL",
    "PushEvent",
    "SecurityMsg",
    "TcpPushClient",
    "TickerMsg",
    "TickerNotifyMsg",
    "TimeShareMsg",
    "TradeStockDeliverNotifyMsg",
    "decode_notify_frame",
    "decode_notify_message",
    "encode_notify_frame",
    "pack_frame",
    "unpack_frame",
    "unpack_header",
]
