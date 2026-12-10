"""Market data pull & subscription API endpoints (11 routes)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from huasheng.api.common import BaseAPI
from huasheng.constants import (
    CycType,
    DepthBookType,
    Direction,
    ExRightFlag,
    HQSubscribeTopicId,
    MktTmType,
    OptionPriceFlag,
    OptionType,
    Routes,
)
from huasheng.errors import ValidationError
from huasheng.models.common import (
    SecurityParam,
    SuccessResult,
    extract_list,
    extract_str_list,
)
from huasheng.models.market import (
    BasicQot,
    BrokerQueue,
    KlineData,
    OrderBook,
    TickerData,
    TimeShareData,
)
from huasheng.symbols import ResolvedSymbol

SecurityInput = SecurityParam | ResolvedSymbol | dict[str, Any]


def _to_security_wire(security: SecurityInput) -> dict[str, Any]:
    if isinstance(security, SecurityParam):
        return security.to_wire()
    if isinstance(security, ResolvedSymbol):
        return security.to_security_param()
    if isinstance(security, dict):
        data_type = security.get("dataType", security.get("data_type"))
        code = security.get("code")
        if data_type is None or code is None:
            raise ValidationError(
                "Security dict must include 'dataType' and 'code'",
                code="INVALID_SECURITY",
            )
        return {"dataType": int(data_type), "code": str(code)}
    raise TypeError(f"Unsupported security input type: {type(security).__name__}")


class MarketAPI(BaseAPI):
    """All 11 `/hq/*` market data query and subscription endpoints."""

    def query_basic_qot(
        self,
        securities: Sequence[SecurityInput],
        need_delay_flag: str = "",
        mkt_tm_type: int | MktTmType = MktTmType.MID_SESSION,
    ) -> list[BasicQot]:
        """Query real-time basic quotes (`POST /hq/BasicQot`).

        Note: `mkt_tm_type=0` for HK/SH/SZ; `1/-1/-2/-3` for US sessions.
        """
        raw = self._post(
            Routes.HQ_BASIC_QOT,
            {
                "security": [_to_security_wire(sec) for sec in securities],
                "needDelayFlag": need_delay_flag,
                "mktTmType": int(mkt_tm_type),
            },
        )
        return [BasicQot.model_validate(item) for item in extract_list(raw, key="basicQot")]

    def query_order_book(
        self,
        security: SecurityInput,
        mkt_tm_type: int | MktTmType = MktTmType.MID_SESSION,
        depth_book_type: int | DepthBookType | None = None,
    ) -> OrderBook:
        """Query level-2 order book (`POST /hq/OrderBook`)."""
        params: dict[str, Any] = {
            "security": _to_security_wire(security),
            "mktTmType": int(mkt_tm_type),
        }
        if depth_book_type is not None:
            params["depthBookType"] = int(depth_book_type)
        raw = self._post(Routes.HQ_ORDER_BOOK, params)
        return OrderBook.from_gateway(raw)

    def query_kline(
        self,
        security: SecurityInput,
        start_date: str | int,
        direction: int | Direction = Direction.QUERY_LEFT,
        ex_right_flag: int | ExRightFlag = ExRightFlag.BFQ,
        cyc_type: int | CycType = CycType.DAY,
        limit: int = 30,
    ) -> KlineData:
        """Query historical candlestick bars (`POST /hq/KL`)."""
        raw = self._post(
            Routes.HQ_KL,
            {
                "security": _to_security_wire(security),
                "startDate": start_date,
                "direction": int(direction),
                "exRightFlag": int(ex_right_flag),
                "cycType": int(cyc_type),
                "limit": int(limit),
            },
        )
        return KlineData.from_gateway(raw)

    def query_time_share(
        self,
        security: SecurityInput,
        mkt_tm_type: int | MktTmType = MktTmType.MID_SESSION,
    ) -> TimeShareData:
        """Query intraday time-share points (`POST /hq/TimeShare`)."""
        raw = self._post(
            Routes.HQ_TIME_SHARE,
            {
                "security": _to_security_wire(security),
                "mktTmType": int(mkt_tm_type),
            },
        )
        return TimeShareData.from_gateway(raw)

    def query_ticker(
        self,
        security: SecurityInput,
        limit: int = 50,
        mkt_tm_type: int | MktTmType = MktTmType.MID_SESSION,
    ) -> TickerData:
        """Query recent tick-by-tick trades (`POST /hq/Ticker`)."""
        raw = self._post(
            Routes.HQ_TICKER,
            {
                "security": _to_security_wire(security),
                "limit": int(limit),
                "mktTmType": int(mkt_tm_type),
            },
        )
        return TickerData.from_gateway(raw)

    def query_broker(self, security: SecurityInput) -> BrokerQueue:
        """Query HK broker queue (`POST /hq/Broker`, HK-only)."""
        raw = self._post(Routes.HQ_BROKER, {"security": _to_security_wire(security)})
        return BrokerQueue.from_gateway(raw)

    def query_us_option_chain_expire_date(self, security_code: str) -> list[str]:
        """Query US option expiration dates (`POST /hq/UsOptionChainExpireDate`)."""
        raw = self._post(
            Routes.HQ_US_OPTION_CHAIN_EXPIRE_DATE,
            {"securityCode": security_code},
        )
        return extract_str_list(raw, key="expireDate")

    def query_us_option_chain_code(
        self,
        security_code: str,
        expire_date: str,
        flag_in_out: int | OptionPriceFlag | None = None,
        option_type: str | OptionType | None = None,
    ) -> list[str]:
        """Query US option contract codes for a given expiry (`POST /hq/UsOptionChainCode`)."""
        params: dict[str, Any] = {
            "securityCode": security_code,
            "expireDate": expire_date,
        }
        if flag_in_out is not None:
            params["flagInOut"] = int(flag_in_out)
        if option_type is not None:
            params["optionType"] = str(option_type)
        raw = self._post(Routes.HQ_US_OPTION_CHAIN_CODE, params)
        return extract_str_list(raw, key="optionCode")

    def query_us_overnight_trade_codes(self) -> list[str]:
        """Query US overnight tradable stock codes (`POST /hq/UsOverNightTradeCodes`)."""
        raw = self._post(Routes.HQ_US_OVERNIGHT_TRADE_CODES, {})
        return extract_str_list(raw, key="securityCodes")

    def subscribe(
        self,
        topic_id: int | HQSubscribeTopicId,
        securities: Sequence[SecurityInput],
    ) -> SuccessResult:
        """Subscribe to market data push topic (`POST /hq/Subscribe`)."""
        raw = self._post(
            Routes.HQ_SUBSCRIBE,
            {
                "topicId": int(topic_id),
                "security": [_to_security_wire(sec) for sec in securities],
            },
        )
        return SuccessResult.from_gateway(raw)

    def unsubscribe(
        self,
        topic_id: int | HQSubscribeTopicId,
        securities: Sequence[SecurityInput],
    ) -> SuccessResult:
        """Unsubscribe from market data push topic (`POST /hq/Unsubscribe`)."""
        raw = self._post(
            Routes.HQ_UNSUBSCRIBE,
            {
                "topicId": int(topic_id),
                "security": [_to_security_wire(sec) for sec in securities],
            },
        )
        return SuccessResult.from_gateway(raw)


__all__ = ["MarketAPI", "SecurityInput"]
