"""Pydantic v2 models for the 6 active TCP Protobuf push notification payloads."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from huasheng.constants import NotifyMsgType
from huasheng.models.common import HuashengModel, SecurityParam
from huasheng.models.market import BasicQot, BrokerEntry, OrderBookEntry, TickerItem
from huasheng.push import PushEvent


class TradeStockDeliverPush(HuashengModel):
    """Typed model for `TradeStockDeliverNotify` (NotifyMsgType 1 & 2)."""

    fund_account: str | None = Field(default=None, alias="fundAccount")
    stock_code: str = Field(default="", alias="stockCode")
    stock_name: str | None = Field(default=None, alias="stockName")
    entrust_bs: str | None = Field(default=None, alias="entrustBs")
    business_price: str | None = Field(default=None, alias="businessPrice")
    business_amount: str | None = Field(default=None, alias="businessAmount")
    business_date: str | None = Field(default=None, alias="businessDate")
    business_time: str | None = Field(default=None, alias="businessTime")
    exchange_type: str | None = Field(default=None, alias="exchangeType")
    entrust_status: str | None = Field(default=None, alias="entrustStatus")
    client_id: str | None = Field(default=None, alias="clientId")
    entrust_no: str | None = Field(default=None, alias="entrustNo")
    sum_business_amount: str | None = Field(default=None, alias="sumBusinessAmount")
    sum_business_balance: str | None = Field(default=None, alias="sumBusinessBalance")
    original_amount: str | None = Field(default=None, alias="originalAmount")
    original_price: str | None = Field(default=None, alias="originalPrice")
    left_amount: str | None = Field(default=None, alias="leftAmount")
    entrust_price: str | None = Field(default=None, alias="entrustPrice")
    entrust_amount: str | None = Field(default=None, alias="entrustAmount")
    record_no: str | None = Field(default=None, alias="recordNo")
    remark: str | None = None
    match_no: str | None = Field(default=None, alias="matchNo")


class BasicQotPush(HuashengModel):
    """Typed model for `BasicQotNotify` (NotifyMsgType 20003)."""

    security: SecurityParam | None = None
    basic_qot: BasicQot | None = Field(default=None, alias="basicQot")


class OrderBookFullPush(HuashengModel):
    """Typed model for `OrderBookFullNotify` (NotifyMsgType 20001)."""

    security: SecurityParam | None = None
    side: int = 0
    order_book_list: list[OrderBookEntry] = Field(default_factory=list, alias="orderBookList")
    mkt_tm_type: int | None = Field(default=None, alias="mktTmType")


class BrokerPush(HuashengModel):
    """Typed model for `BrokerNotify` (NotifyMsgType 20002)."""

    security: SecurityParam | None = None
    side: int = 0
    broker_list: list[BrokerEntry] = Field(default_factory=list, alias="brokerList")


class TickerPush(HuashengModel):
    """Typed model for `TickerNotify` (NotifyMsgType 20004)."""

    security: SecurityParam | None = None
    ticker: TickerItem | None = None


class RawPushPayload(HuashengModel):
    """Fallback payload model for legacy (TrsStockDeliverMsgType=0) or unknown notifications."""

    ignored: bool = False
    type_url: str = ""
    raw_b64: str = ""


PushPayloadModel = (
    TradeStockDeliverPush
    | BasicQotPush
    | OrderBookFullPush
    | BrokerPush
    | TickerPush
    | RawPushPayload
)


class PushEnvelope(HuashengModel):
    """Typed wrapper around a decoded `PushEvent`."""

    notify_msg_type: int
    notify_id: str = ""
    notify_time: int = 0
    event_type: str
    serial_no: int = 0
    payload: PushPayloadModel
    raw_data: dict[str, Any] = Field(default_factory=dict)


def parse_push_event(event: PushEvent) -> PushEnvelope:
    """Hydrate a decoded `PushEvent` into a typed `PushEnvelope`."""
    msg_type = event.notify_msg_type
    data = event.data

    payload: PushPayloadModel
    if msg_type in (
        int(NotifyMsgType.TRADE_STOCK_DELIVER),
        int(NotifyMsgType.FUTURES_TRADE_STOCK_DELIVER),
    ):
        payload = TradeStockDeliverPush.model_validate(data)
    elif msg_type == int(NotifyMsgType.BASIC_QOT):
        payload = BasicQotPush.model_validate(data)
    elif msg_type == int(NotifyMsgType.ORDER_BOOK):
        payload = OrderBookFullPush.model_validate(data)
    elif msg_type == int(NotifyMsgType.BROKER_QUEUE):
        payload = BrokerPush.model_validate(data)
    elif msg_type == int(NotifyMsgType.TICKER):
        payload = TickerPush.model_validate(data)
    else:
        payload = RawPushPayload.model_validate(data)

    return PushEnvelope(
        notify_msg_type=event.notify_msg_type,
        notify_id=event.notify_id,
        notify_time=event.notify_time,
        event_type=event.event_type,
        serial_no=event.serial_no,
        payload=payload,
        raw_data=data,
    )


__all__ = [
    "BasicQotPush",
    "BrokerPush",
    "OrderBookFullPush",
    "PushEnvelope",
    "PushPayloadModel",
    "RawPushPayload",
    "TickerPush",
    "TradeStockDeliverPush",
    "parse_push_event",
]
