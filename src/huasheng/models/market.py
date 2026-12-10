"""Pydantic v2 models for Huasheng `/hq/*` market data endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, Field

from huasheng.models.common import HuashengModel, SecurityParam, extract_dict, extract_list


class FutureBasicQotExData(HuashengModel):
    """Futures extended quote fields in BasicQot."""

    expiry_date: str | None = Field(default=None, alias="expiryDate")
    expiry_date_distance: int | None = Field(default=None, alias="expiryDateDistance")
    pre_settle: str | None = Field(default=None, alias="preSettle")
    open_interest: str | None = Field(default=None, alias="openInterest")
    pre_open_interest: str | None = Field(default=None, alias="preOpenInterest")
    daily_increment: str | None = Field(default=None, alias="dailyIncrement")
    multiplier: str | None = None
    main_contract_code: str | None = Field(default=None, alias="mainContractCode")


class OptionBasicQotExData(HuashengModel):
    """US Option extended quote & Greeks fields in BasicQot."""

    strike_price: str | None = Field(default=None, alias="strikePrice")
    open_interest: str | None = Field(default=None, alias="openInterest")
    expire_date: str | None = Field(default=None, alias="expireDate")
    premium: str | None = None
    intrinsic_value: str | None = Field(default=None, alias="intrinsicValue")
    due_date: str | None = Field(default=None, alias="dueDate")
    iv: str | None = None
    time_value: str | None = Field(default=None, alias="timeValue")
    actual_leverage: str | None = Field(default=None, alias="actualLeverage")
    delta: str | None = None
    gamma: str | None = None
    vega: str | None = None
    theta: str | None = None
    rho: str | None = None


class BasicQot(HuashengModel):
    """Real-time basic quote item returned by `/hq/BasicQot`."""

    security: SecurityParam | None = None
    is_suspended: bool = Field(default=False, alias="isSuspended")
    open_price: float = Field(default=0.0, alias="openPrice")
    high_price: float = Field(default=0.0, alias="highPrice")
    low_price: float = Field(default=0.0, alias="lowPrice")
    last_price: float = Field(default=0.0, alias="lastPrice")
    last_close_price: float = Field(default=0.0, alias="lastClosePrice")
    price_spread: float = Field(default=0.0, alias="priceSpread")
    volume: int = 0
    turnover: float = 0.0
    turnover_rate: float = Field(default=0.0, alias="turnoverRate")
    amplitude: float = 0.0
    sec_status: int | None = Field(default=None, alias="secStatus")
    list_time: str | None = Field(default=None, alias="listTime")
    future_ex_data: FutureBasicQotExData | None = Field(default=None, alias="futureExData")
    option_ex_data: OptionBasicQotExData | None = Field(default=None, alias="optionExData")
    lot_size: int = Field(default=0, alias="lotSize")
    trade_time: str | None = Field(default=None, alias="tradeTime")
    market_time: str | None = Field(default=None, alias="marketTime")
    stock_status: str | None = Field(default=None, alias="stockStatus")
    volume_str: str | None = Field(default=None, alias="volumeStr")
    mkt_tm_type: int | None = Field(default=None, alias="mktTmType")


class OrderBookEntry(HuashengModel):
    """Single ask/bid level in `/hq/OrderBook`."""

    level: int = 0
    price: float = 0.0
    volume: int = 0
    order_count: int | None = Field(
        default=None,
        validation_alias=AliasChoices("orederCount", "orderCount", "order_count"),
        serialization_alias="orederCount",
    )
    broker_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("brokeId", "brokerId", "broker_id"),
        serialization_alias="brokeId",
    )


class OrderBook(HuashengModel):
    """Order book snapshot returned by `/hq/OrderBook`."""

    security: SecurityParam | None = None
    ask_list: list[OrderBookEntry] = Field(default_factory=list, alias="orderBookAskList")
    bid_list: list[OrderBookEntry] = Field(default_factory=list, alias="orderBookBidList")
    spread_level: float | None = Field(default=None, alias="spreadLevel")

    @classmethod
    def from_gateway(cls, payload: Any) -> OrderBook:
        data = extract_dict(payload)
        sec_raw = data.get("security")
        security = SecurityParam.model_validate(sec_raw) if isinstance(sec_raw, dict) else None
        asks = [
            OrderBookEntry.model_validate(item)
            for item in extract_list(data.get("orderBookAskList"))
        ]
        bids = [
            OrderBookEntry.model_validate(item)
            for item in extract_list(data.get("orderBookBidList"))
        ]
        spread = data.get("spreadLevel")
        spread_val: float | None = None
        if spread is not None and not (isinstance(spread, str) and spread.strip() == ""):
            spread_val = float(spread)
        return cls(
            security=security,
            orderBookAskList=asks,
            orderBookBidList=bids,
            spreadLevel=spread_val,
        )


class KlineBar(HuashengModel):
    """Single OHLCV candlestick bar returned by `/hq/KL`."""

    date: str = ""
    high_price: float = Field(default=0.0, alias="highPrice")
    open_price: float = Field(default=0.0, alias="openPrice")
    low_price: float = Field(default=0.0, alias="lowPrice")
    close_price: float = Field(default=0.0, alias="closePrice")
    last_close_price: float = Field(default=0.0, alias="lastClosePrice")
    volume: int = 0
    turnover: float = 0.0
    timestamp: int = 0
    time: str | None = None


class KlineData(HuashengModel):
    """Candlestick response returned by `/hq/KL`."""

    security: SecurityParam | None = None
    kline: list[KlineBar] = Field(default_factory=list)

    @classmethod
    def from_gateway(cls, payload: Any) -> KlineData:
        data = extract_dict(payload)
        sec_raw = data.get("security")
        security = SecurityParam.model_validate(sec_raw) if isinstance(sec_raw, dict) else None
        bars = [KlineBar.model_validate(item) for item in extract_list(payload, key="kline")]
        return cls(security=security, kline=bars)


class TimeSharePoint(HuashengModel):
    """Single intraday minute point returned by `/hq/TimeShare`."""

    time: str = ""
    price: float = 0.0
    last_close_price: float = Field(default=0.0, alias="lastClosePrice")
    avg_price: float = Field(default=0.0, alias="avgPrice")
    volume: int = 0
    turnover: float = 0.0


class TimeShareData(HuashengModel):
    """Intraday time-share response returned by `/hq/TimeShare`."""

    security: SecurityParam | None = None
    time_share: list[TimeSharePoint] = Field(default_factory=list, alias="timeShare")

    @classmethod
    def from_gateway(cls, payload: Any) -> TimeShareData:
        data = extract_dict(payload)
        sec_raw = data.get("security")
        security = SecurityParam.model_validate(sec_raw) if isinstance(sec_raw, dict) else None
        points = [
            TimeSharePoint.model_validate(item) for item in extract_list(payload, key="timeShare")
        ]
        return cls(security=security, timeShare=points)


class TickerItem(HuashengModel):
    """Single tick-by-tick trade item returned by `/hq/Ticker`."""

    time: str = ""
    side: int = 0
    price: float = 0.0
    volume: int = 0
    turnover: float = 0.0
    type: int = 0
    timestamp: int = 0
    mkt_tm_type: int | None = Field(default=None, alias="mktTmType")


class TickerData(HuashengModel):
    """Tick-by-tick response returned by `/hq/Ticker`."""

    security: SecurityParam | None = None
    ticker: list[TickerItem] = Field(default_factory=list)

    @classmethod
    def from_gateway(cls, payload: Any) -> TickerData:
        data = extract_dict(payload)
        sec_raw = data.get("security")
        security = SecurityParam.model_validate(sec_raw) if isinstance(sec_raw, dict) else None
        ticks = [TickerItem.model_validate(item) for item in extract_list(payload, key="ticker")]
        return cls(security=security, ticker=ticks)


class BrokerEntry(HuashengModel):
    """Broker queue entry in `/hq/Broker` (HK-only)."""

    level: int = 0
    item: str = ""
    type: int | str | None = None
    name: str | None = None


class BrokerQueue(HuashengModel):
    """Broker queue response returned by `/hq/Broker`."""

    security: SecurityParam | None = None
    ask_list: list[BrokerEntry] = Field(default_factory=list, alias="brokerAskList")
    bid_list: list[BrokerEntry] = Field(default_factory=list, alias="brokerBidList")

    @classmethod
    def from_gateway(cls, payload: Any) -> BrokerQueue:
        data = extract_dict(payload)
        sec_raw = data.get("security")
        security = SecurityParam.model_validate(sec_raw) if isinstance(sec_raw, dict) else None
        asks = [
            BrokerEntry.model_validate(item) for item in extract_list(data.get("brokerAskList"))
        ]
        bids = [
            BrokerEntry.model_validate(item) for item in extract_list(data.get("brokerBidList"))
        ]
        return cls(security=security, brokerAskList=asks, brokerBidList=bids)


__all__ = [
    "BasicQot",
    "BrokerEntry",
    "BrokerQueue",
    "FutureBasicQotExData",
    "KlineBar",
    "KlineData",
    "OptionBasicQotExData",
    "OrderBook",
    "OrderBookEntry",
    "TickerData",
    "TickerItem",
    "TimeShareData",
    "TimeSharePoint",
]
