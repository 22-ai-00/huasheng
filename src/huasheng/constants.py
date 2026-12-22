"""Official Huasheng (华盛通) OpenAPI v2.3.0 / PB v2.2.0 constants, routes, and enums."""

from __future__ import annotations

from enum import IntEnum, StrEnum

# Default connection & protocol constants
DEFAULT_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 11111
DEFAULT_TCP_PORT = 11112
DEFAULT_TIMEOUT = 10.0
DEFAULT_READ_RETRIES = 2
DEFAULT_MAX_PRICE_DEVIATION_PCT = 10.0

# Huasheng documented protocol AES-128-ECB key (Base64, 16 bytes decoded)
DEFAULT_TRADE_AES_KEY = "m+qS04/2CH1OweCnmXZ3TDZkCQS+hBzY"

# TCP binary header format: 151 bytes little-endian
TCP_HEADER_FMT = "<2s1h2B2I128sBQ"
TCP_HEADER_FLAG = b"HS"
TCP_HEADER_SIZE = 151
MAX_TCP_BODY_LEN = 16 * 1024 * 1024  # 16 MiB safety bound


class Routes:
    """All 54 canonical HTTP routes supported by HSOpenAPIGateway."""

    # A. Common & FX (1)
    HS_QUERY_RATE_LIST = "/hs/rate/queryList"

    # B. Trade Session & Push Control (4)
    TRADE_LOGIN = "/trade/TradeLogin"
    TRADE_LOGOUT = "/trade/TradeLogout"
    TRADE_SUBSCRIBE = "/trade/TradeSubscribe"
    TRADE_UNSUBSCRIBE = "/trade/TradeUnsubscribe"

    # C. Account, Funds, Positions & Cash Flow (4)
    TRADE_QUERY_MARGIN_FUND_INFO = "/trade/TradeQueryMarginFundInfo"
    TRADE_QUERY_HOLDS_LIST = "/trade/TradeQueryHoldsList"
    TRADE_QUERY_REAL_FUND_JOUR_LIST = "/trade/TradeQueryRealFundJourList"
    TRADE_QUERY_HISTORY_FUND_JOUR_LIST = "/trade/TradeQueryHistoryFundJourList"

    # D. Stock / Option Orders, Margin & Pre-Trade Queries (16)
    TRADE_ENTRUST = "/trade/TradeEntrust"
    TRADE_CANCEL_ENTRUST = "/trade/TradeCancelEntrust"
    TRADE_BATCH_CANCEL_ENTRUST = "/trade/TradeBatchCancelEntrust"
    TRADE_CHANGE_ENTRUST = "/trade/TradeChangeEntrust"
    TRADE_QUERY_MAX_AVAILABLE_ASSET = "/trade/TradeQueryMaxAvailableAsset"
    TRADE_QUERY_REAL_ENTRUST_LIST = "/trade/TradeQueryRealEntrustList"
    TRADE_QUERY_HISTORY_ENTRUST_LIST = "/trade/TradeQueryHistoryEntrustList"
    TRADE_QUERY_REAL_DELIVER_LIST = "/trade/TradeQueryRealDeliverList"
    TRADE_QUERY_HISTORY_DELIVER_LIST = "/trade/TradeQueryHistoryDeliverList"
    TRADE_QUERY_REAL_COND_ORDER_LIST = "/trade/TradeQueryRealCondOrderList"
    TRADE_QUERY_HISTORY_COND_ORDER_LIST = "/trade/TradeQueryHistoryCondOrderList"
    TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT = "/trade/TradeQueryBeforeAndAfterSupport"
    TRADE_QUERY_MARGIN_FULL_INFO = "/trade/TradeQueryMarginFullInfo"
    TRADE_QUERY_BUY_AMOUNT = "/trade/TradeQueryBuyAmount"
    TRADE_QUERY_SELL_AMOUNT = "/trade/TradeQuerySellAmount"
    TRADE_QUERY_STOCK_SHORT_INFO = "/trade/TradeQueryStockShortInfo"

    # E. Algo Trading (7)
    ALGO_ADD_ORDER = "/trade/AlgoAddOrder"
    ALGO_CANCEL_ORDER = "/trade/AlgoCancelOrder"
    ALGO_CANCEL_ENTRUST = "/trade/AlgoCancelEntrust"
    ALGO_CHANGE_ORDER = "/trade/AlgoChangeOrder"
    ALGO_ACTION_ORDER = "/trade/AlgoActionOrder"
    ALGO_QUERY_ORDER_LIST = "/trade/AlgoQueryOrderList"
    ALGO_QUERY_ENTRUST_ID_LIST = "/trade/AlgoQueryEntrustIdList"

    # F. Futures Trading (11)
    FUTURES_QUERY_FUND_INFO = "/trade/FuturesQueryFundInfo"
    FUTURES_QUERY_HOLDS_LIST = "/trade/FuturesQueryHoldsList"
    FUTURES_QUERY_MAX_BUY_SELL_AMOUNT = "/trade/FuturesQueryMaxBuySellAmount"
    FUTURES_QUERY_PRODUCT_INFO = "/trade/FuturesQueryProductInfo"
    FUTURES_ENTRUST = "/trade/FuturesEntrust"
    FUTURES_CANCEL_ENTRUST = "/trade/FuturesCancelEntrust"
    FUTURES_MODIFY_ENTRUST = "/trade/FuturesModifyEntrust"
    FUTURES_QUERY_REAL_ENTRUST_LIST = "/trade/FuturesQueryRealEntrustList"
    FUTURES_QUERY_HISTORY_ENTRUST_LIST = "/trade/FuturesQueryHistoryEntrustList"
    FUTURES_QUERY_REAL_DELIVER_LIST = "/trade/FuturesQueryRealDeliverList"
    FUTURES_QUERY_HISTORY_DELIVER_LIST = "/trade/FuturesQueryHistoryDeliverList"

    # G. Market Data Pull & Subscription (11)
    HQ_BASIC_QOT = "/hq/BasicQot"
    HQ_ORDER_BOOK = "/hq/OrderBook"
    HQ_KL = "/hq/KL"
    HQ_TIME_SHARE = "/hq/TimeShare"
    HQ_TICKER = "/hq/Ticker"
    HQ_BROKER = "/hq/Broker"
    HQ_US_OPTION_CHAIN_EXPIRE_DATE = "/hq/UsOptionChainExpireDate"
    HQ_US_OPTION_CHAIN_CODE = "/hq/UsOptionChainCode"
    HQ_US_OVERNIGHT_TRADE_CODES = "/hq/UsOverNightTradeCodes"
    HQ_SUBSCRIBE = "/hq/Subscribe"
    HQ_UNSUBSCRIBE = "/hq/Unsubscribe"


ALL_ROUTES: frozenset[str] = frozenset(
    {
        Routes.HS_QUERY_RATE_LIST,
        Routes.TRADE_LOGIN,
        Routes.TRADE_LOGOUT,
        Routes.TRADE_SUBSCRIBE,
        Routes.TRADE_UNSUBSCRIBE,
        Routes.TRADE_QUERY_MARGIN_FUND_INFO,
        Routes.TRADE_QUERY_HOLDS_LIST,
        Routes.TRADE_QUERY_REAL_FUND_JOUR_LIST,
        Routes.TRADE_QUERY_HISTORY_FUND_JOUR_LIST,
        Routes.TRADE_ENTRUST,
        Routes.TRADE_CANCEL_ENTRUST,
        Routes.TRADE_BATCH_CANCEL_ENTRUST,
        Routes.TRADE_CHANGE_ENTRUST,
        Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET,
        Routes.TRADE_QUERY_REAL_ENTRUST_LIST,
        Routes.TRADE_QUERY_HISTORY_ENTRUST_LIST,
        Routes.TRADE_QUERY_REAL_DELIVER_LIST,
        Routes.TRADE_QUERY_HISTORY_DELIVER_LIST,
        Routes.TRADE_QUERY_REAL_COND_ORDER_LIST,
        Routes.TRADE_QUERY_HISTORY_COND_ORDER_LIST,
        Routes.TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT,
        Routes.TRADE_QUERY_MARGIN_FULL_INFO,
        Routes.TRADE_QUERY_BUY_AMOUNT,
        Routes.TRADE_QUERY_SELL_AMOUNT,
        Routes.TRADE_QUERY_STOCK_SHORT_INFO,
        Routes.ALGO_ADD_ORDER,
        Routes.ALGO_CANCEL_ORDER,
        Routes.ALGO_CANCEL_ENTRUST,
        Routes.ALGO_CHANGE_ORDER,
        Routes.ALGO_ACTION_ORDER,
        Routes.ALGO_QUERY_ORDER_LIST,
        Routes.ALGO_QUERY_ENTRUST_ID_LIST,
        Routes.FUTURES_QUERY_FUND_INFO,
        Routes.FUTURES_QUERY_HOLDS_LIST,
        Routes.FUTURES_QUERY_MAX_BUY_SELL_AMOUNT,
        Routes.FUTURES_QUERY_PRODUCT_INFO,
        Routes.FUTURES_ENTRUST,
        Routes.FUTURES_CANCEL_ENTRUST,
        Routes.FUTURES_MODIFY_ENTRUST,
        Routes.FUTURES_QUERY_REAL_ENTRUST_LIST,
        Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST,
        Routes.FUTURES_QUERY_REAL_DELIVER_LIST,
        Routes.FUTURES_QUERY_HISTORY_DELIVER_LIST,
        Routes.HQ_BASIC_QOT,
        Routes.HQ_ORDER_BOOK,
        Routes.HQ_KL,
        Routes.HQ_TIME_SHARE,
        Routes.HQ_TICKER,
        Routes.HQ_BROKER,
        Routes.HQ_US_OPTION_CHAIN_EXPIRE_DATE,
        Routes.HQ_US_OPTION_CHAIN_CODE,
        Routes.HQ_US_OVERNIGHT_TRADE_CODES,
        Routes.HQ_SUBSCRIBE,
        Routes.HQ_UNSUBSCRIBE,
    }
)

# ADR-0003 closed set of 12 state-mutating routes (never auto-retry)
MUTATION_ROUTES: frozenset[str] = frozenset(
    {
        Routes.TRADE_ENTRUST,
        Routes.TRADE_CANCEL_ENTRUST,
        Routes.TRADE_BATCH_CANCEL_ENTRUST,
        Routes.TRADE_CHANGE_ENTRUST,
        Routes.ALGO_ADD_ORDER,
        Routes.ALGO_CANCEL_ORDER,
        Routes.ALGO_CANCEL_ENTRUST,
        Routes.ALGO_CHANGE_ORDER,
        Routes.ALGO_ACTION_ORDER,
        Routes.FUTURES_ENTRUST,
        Routes.FUTURES_CANCEL_ENTRUST,
        Routes.FUTURES_MODIFY_ENTRUST,
    }
)


class StatusCode(StrEnum):
    """Official Gateway / upstream numeric status codes."""

    RET_OK = "0000"
    UNKNOWN_ERROR = "1001"
    SIGN_ERROR = "1002"
    ENCRYPT_ERROR = "1003"
    SOCKET_NOT_INIT = "1004"
    DEPRECATED = "1005"
    UNAUTHORIZED = "1006"
    DUPLICATE_SUBMIT = "1007"
    INVOKE_FAILED = "1008"
    NOT_FOUND = "1009"
    ILLEGAL_REQUEST = "1010"
    SERVICE_BUSY = "1011"
    NOT_LOGGED_IN = "1012"
    KICKED_OFFLINE = "1013"
    LOGIN_TIMEOUT = "1014"
    INVOKE_TIMEOUT = "1015"
    INVALID_PARAM = "1016"
    CONNECT_FAILED = "1017"
    RECONNECTING = "1018"
    TRADE_LOGIN_OVERTIME = "112"
    BIZ_PARAM_ERROR = "2001"
    BIZ_PARAM_LIMIT_ERROR = "2002"
    BIZ_PROCESS_FAIL = "9999"
    FUTURES_LOGIN_TIMEOUT = "20033"
    PRODUCT_QUERY_FAILED = "40001"
    CONTRACT_QUERY_FAILED = "40002"


TRANSIENT_STATUS_CODES: frozenset[str] = frozenset(
    {
        StatusCode.SERVICE_BUSY,
        StatusCode.INVOKE_TIMEOUT,
        StatusCode.RECONNECTING,
    }
)

AUTH_STATUS_CODES: frozenset[str] = frozenset(
    {
        StatusCode.UNAUTHORIZED,
        StatusCode.NOT_LOGGED_IN,
        StatusCode.KICKED_OFFLINE,
        StatusCode.LOGIN_TIMEOUT,
        StatusCode.TRADE_LOGIN_OVERTIME,
        StatusCode.FUTURES_LOGIN_TIMEOUT,
    }
)

VALIDATION_STATUS_CODES: frozenset[str] = frozenset(
    {
        StatusCode.INVALID_PARAM,
        StatusCode.BIZ_PARAM_ERROR,
        StatusCode.BIZ_PARAM_LIMIT_ERROR,
    }
)


class ExchangeType(StrEnum):
    """Trading exchangeType codes."""

    K = "K"  # Hong Kong
    P = "P"  # US
    V = "v"  # Shenzhen Stock Connect
    T = "t"  # Shanghai Stock Connect


class DataType(IntEnum):
    """Security dataType codes (official market & trade data dictionary)."""

    # Hong Kong
    HK_STOCK = 10000
    HK_INDEX = 10001
    HK_ETF = 10002
    HK_WARRANT = 10003
    HK_CBBC = 10004
    HK_BOND = 10005
    HK_INDUSTRY = 10006
    HK_CONCEPT = 10007
    HK_FUTURES = 10009
    HK_INDEX_FUTURES = 10010
    HK_STOCK_FUTURES = 10011
    HK_DIVIDEND_POINT_INDEX_FUTURES = 10012
    HK_RMB_CURRENCY_FUTURES = 10013
    HK_CESC_INDEX_FUTURES = 10014
    HK_VOLATILITY_INDEX_FUTURES = 10015
    HK_INLINE = 10016

    # US
    US_STOCK = 20000
    US_INDEX = 20001
    US_ETF = 20002
    US_OPTION = 20003
    US_INDUSTRY = 20006
    US_CONCEPT = 20007
    US_OTC = 20009

    # A-Share (SH / SZ)
    ASHARE_STOCK = 30000
    ASHARE_INDEX = 30001
    ASHARE_ETF = 30002
    ASHARE_INDUSTRY = 30006
    ASHARE_CONCEPT = 30007
    ASHARE_KSH = 30008

    # Global Futures (21000-21069)
    FUTURES_BZ = 21000
    FUTURES_CL = 21001
    FUTURES_QM = 21002
    FUTURES_RB = 21003
    FUTURES_HO = 21004
    FUTURES_NG = 21005
    FUTURES_ZC = 21006
    FUTURES_ZS = 21007
    FUTURES_ZW = 21008
    FUTURES_ZR = 21009
    FUTURES_ZL = 21010
    FUTURES_ZM = 21011
    FUTURES_GC = 21012
    FUTURES_SI = 21013
    FUTURES_HG = 21014
    FUTURES_PA = 21015
    FUTURES_PL = 21016
    FUTURES_ZT = 21017
    FUTURES_ZF = 21018
    FUTURES_ZN = 21019
    FUTURES_ZB = 21020
    FUTURES_6E = 21021
    FUTURES_6J = 21022
    FUTURES_J7 = 21023
    FUTURES_6N = 21024
    FUTURES_6S = 21025
    FUTURES_6A = 21026
    FUTURES_6B = 21027
    FUTURES_6C = 21028
    FUTURES_YM = 21029
    FUTURES_MYM = 21030
    FUTURES_ES = 21031
    FUTURES_MES = 21032
    FUTURES_NQ = 21033
    FUTURES_MNQ = 21034
    FUTURES_RTY = 21035
    FUTURES_M2K = 21036
    FUTURES_EMD = 21037
    FUTURES_LBR = 21038
    FUTURES_GF = 21039
    FUTURES_HE = 21040
    FUTURES_LE = 21041
    FUTURES_CT = 21042
    FUTURES_SB = 21043
    FUTURES_KC = 21044
    FUTURES_CC = 21045
    FUTURES_OJ = 21046
    FUTURES_QO = 21047
    FUTURES_QI = 21048
    FUTURES_QC = 21049
    FUTURES_RY = 21050
    FUTURES_E7 = 21051
    FUTURES_DX = 21052
    FUTURES_NIY = 21053
    FUTURES_QG = 21054
    FUTURES_2YY = 21055
    FUTURES_5YY = 21056
    FUTURES_10Y = 21057
    FUTURES_30Y = 21058
    FUTURES_M6E = 21059
    FUTURES_M6A = 21060
    FUTURES_M6B = 21061
    FUTURES_MCD = 21062
    FUTURES_MGC = 21063
    FUTURES_SIL = 21064
    FUTURES_MHG = 21065
    FUTURES_NKD = 21066
    FUTURES_ZQ = 21067
    FUTURES_SR3 = 21068
    FUTURES_TN = 21069


FUTURES_ROOT_DATA_TYPE: dict[str, int] = {
    "BZ": DataType.FUTURES_BZ,
    "CL": DataType.FUTURES_CL,
    "QM": DataType.FUTURES_QM,
    "RB": DataType.FUTURES_RB,
    "HO": DataType.FUTURES_HO,
    "NG": DataType.FUTURES_NG,
    "ZC": DataType.FUTURES_ZC,
    "ZS": DataType.FUTURES_ZS,
    "ZW": DataType.FUTURES_ZW,
    "ZR": DataType.FUTURES_ZR,
    "ZL": DataType.FUTURES_ZL,
    "ZM": DataType.FUTURES_ZM,
    "GC": DataType.FUTURES_GC,
    "SI": DataType.FUTURES_SI,
    "HG": DataType.FUTURES_HG,
    "PA": DataType.FUTURES_PA,
    "PL": DataType.FUTURES_PL,
    "ZT": DataType.FUTURES_ZT,
    "ZF": DataType.FUTURES_ZF,
    "ZN": DataType.FUTURES_ZN,
    "ZB": DataType.FUTURES_ZB,
    "6E": DataType.FUTURES_6E,
    "6J": DataType.FUTURES_6J,
    "J7": DataType.FUTURES_J7,
    "6N": DataType.FUTURES_6N,
    "6S": DataType.FUTURES_6S,
    "6A": DataType.FUTURES_6A,
    "6B": DataType.FUTURES_6B,
    "6C": DataType.FUTURES_6C,
    "YM": DataType.FUTURES_YM,
    "MYM": DataType.FUTURES_MYM,
    "ES": DataType.FUTURES_ES,
    "MES": DataType.FUTURES_MES,
    "NQ": DataType.FUTURES_NQ,
    "MNQ": DataType.FUTURES_MNQ,
    "RTY": DataType.FUTURES_RTY,
    "M2K": DataType.FUTURES_M2K,
    "EMD": DataType.FUTURES_EMD,
    "LBR": DataType.FUTURES_LBR,
    "GF": DataType.FUTURES_GF,
    "HE": DataType.FUTURES_HE,
    "LE": DataType.FUTURES_LE,
    "CT": DataType.FUTURES_CT,
    "SB": DataType.FUTURES_SB,
    "KC": DataType.FUTURES_KC,
    "CC": DataType.FUTURES_CC,
    "OJ": DataType.FUTURES_OJ,
    "QO": DataType.FUTURES_QO,
    "QI": DataType.FUTURES_QI,
    "QC": DataType.FUTURES_QC,
    "RY": DataType.FUTURES_RY,
    "E7": DataType.FUTURES_E7,
    "DX": DataType.FUTURES_DX,
    "NIY": DataType.FUTURES_NIY,
    "QG": DataType.FUTURES_QG,
    "2YY": DataType.FUTURES_2YY,
    "5YY": DataType.FUTURES_5YY,
    "10Y": DataType.FUTURES_10Y,
    "30Y": DataType.FUTURES_30Y,
    "M6E": DataType.FUTURES_M6E,
    "M6A": DataType.FUTURES_M6A,
    "M6B": DataType.FUTURES_M6B,
    "MCD": DataType.FUTURES_MCD,
    "MGC": DataType.FUTURES_MGC,
    "SIL": DataType.FUTURES_SIL,
    "MHG": DataType.FUTURES_MHG,
    "NKD": DataType.FUTURES_NKD,
    "ZQ": DataType.FUTURES_ZQ,
    "SR3": DataType.FUTURES_SR3,
    "TN": DataType.FUTURES_TN,
    # HKEX USD/CNH futures root used in official SDK examples (e.g. CUSH2)
    "CUS": DataType.HK_RMB_CURRENCY_FUTURES,
}


class RateType(StrEnum):
    EXCHANGE = "0"
    IMMEDIATE = "1"


class ClientType(IntEnum):
    INTERNET = 0


class QueryType(IntEnum):
    DEFAULT = 0
    MARGIN = 1


class EntrustBs(StrEnum):
    """Order side (`entrustBs`) per official Huasheng OpenAPI docs.

    - ``BUY = "1"``: 多头开仓 (long buy)
    - ``SELL = "2"``: 多头平仓 (long sell)
    - ``SHORT_SELL = "3"``: 空头平仓 (short close / buy-to-cover; historical enum name kept)
    - ``SHORT_BUY = "4"``: 空头开仓 (short open / sell-short; historical enum name kept)
    """

    BUY = "1"
    SELL = "2"
    SHORT_SELL = "3"
    SHORT_BUY = "4"


EntrustBS = EntrustBs


class EntrustType(StrEnum):
    """Order type (entrustType)."""

    AUCTION_LIMIT = "0"
    AUCTION = "1"
    ENHANCED_LIMIT = "2"
    LIMIT = "3"
    SPECIAL_LIMIT = "4"
    MARKET = "5"
    DARK = "6"
    ODD_LOT = "7"
    ICEBERG_MARKET = "8"
    ICEBERG_LIMIT = "9"
    HIDE_MARKET = "10"
    HIDE_LIMIT = "11"

    COND_STOP_PROFIT_POINT = "31"
    COND_STOP_PROFIT_MARKET = "32"
    COND_STOP_LOSS_POINT = "33"
    COND_STOP_LOSS_MARKET = "34"
    COND_TRACK_STOP_LOSS_POINT = "35"
    COND_TRACK_STOP_LOSS_MARKET = "36"


class SessionType(StrEnum):
    """Extended-hours trading sessionType."""

    GENERAL_ORDER_NO = "0"
    GENERAL_ORDER_YES = "1"
    COND_ORDER_DEFAULT = "3"
    COND_ORDER_HK_DEFAULT_HIDDEN = "5"
    COND_ORDER_US_PRE_POST_ONLY = "6"
    COND_ORDER_US_DEFAULT_BEFOREAFTER = "7"
    COND_ORDER_US_PRE_ONLY = "8"
    COND_ORDER_US_POST_ONLY = "9"


class CondTrackType(StrEnum):
    """Conditional tracking mode (`condTrackType`).

    - ``PERCENTAGE = "1"``: 百分比 (valid for trailing stop orders 35/36)
    - ``PRICE = "2"``: 价差 (price spread; valid for trailing stop orders 35/36)
    - ``FIX_PRICE = "3"``: 价格 (appears in query responses only; do not send on placement)
    """

    PERCENTAGE = "1"
    PRICE = "2"
    FIX_PRICE = "3"


class CondStatus(IntEnum):
    PENDING = 1
    FINISH = 2
    PAUSE = 3
    EXPIRE = 4
    DELETE = 5
    ERROR = 6
    INVALID_PROFITLOSS = 8
    INVALID_DIVIDEND = 9
    RECALL = 10


class AlgoType(StrEnum):
    VWAP = "1"
    TWAP = "1001"
    ICE_BERG = "1002"
    TPOV = "1003"
    INLINE = "1005"


AlgoStrategyType = AlgoType


class AlgoEntrustType(StrEnum):
    LIMIT = "1"
    MARKET = "2"


class AlgoActionType(StrEnum):
    START = "1"
    STOP = "2"
    SUSPEND = "3"
    RESUME = "4"


class AlgoSensitivity(StrEnum):
    NEUTRAL = "1"
    AGGRESSIVE = "2"
    PASSIVE = "3"


AlgoStrategySensitivityType = AlgoSensitivity


class FuturesEntrustBs(StrEnum):
    BUY = "1"
    SELL = "2"


class FuturesEntrustType(StrEnum):
    LIMIT = "0"
    AUCTION = "1"
    MARKET = "2"


class FuturesValidTimeType(StrEnum):
    VALID_TODAY = "0"
    DEAL_AND_CANCEL = "1"
    FULL_OR_CANCEL = "2"
    VALID_ON_EXPIRY_DATE = "3"
    VALID_ON_SPECIFIED_DATE = "4"


class FuturesOrderOptions(StrEnum):
    DEFAULT = "0"
    NEXT_DAY = "1"


class MktTmType(IntEnum):
    """Market session type for market data queries."""

    HK_ASHARE = 0
    PRE_MARKET = -1
    MID_SESSION = 1
    AFTER_HOURS = -2
    OVERNIGHT = -3


class DepthBookType(IntEnum):
    DEFAULT = 1
    TOTAL_VIEW = 2
    ARCA_BOOK = 3


class CycType(IntEnum):
    """Candlestick timeframe."""

    DAY = 2
    WEEK = 3
    MONTH = 4
    MINUTE1 = 5
    MINUTE5 = 6
    MINUTE15 = 7
    MINUTE30 = 8
    MINUTE60 = 9
    MINUTE120 = 10
    QUARTER = 11
    YEAR = 12
    DAY5 = 13
    MINUTE3 = 14


class ExRightFlag(IntEnum):
    """Price adjustment mode."""

    BFQ = 0
    QFQ = 1
    HFQ = 2


class Direction(IntEnum):
    """Kline query direction."""

    QUERY_LEFT = 0
    QUERY_RIGHT = 1


class HQSubscribeTopicId(IntEnum):
    """Market data push subscription topic IDs."""

    BASIC_QOT = 11
    TICKER = 14
    BROKER = 16
    ORDER_BOOK = 17
    ARCA_BOOK = 25
    TOTALVIEW_BOOK = 26
    TICKER_BF = 27
    TICKER_AF = 28
    BASIC_QOT_OVERNIGHT = 35
    ORDER_BOOK_OVERNIGHT = 36
    TICKER_OVERNIGHT = 37


class OptionPriceFlag(IntEnum):
    PRICE_IN = 1
    PRICE_OUT = 2


class OptionType(StrEnum):
    CALL = "C"
    PUT = "P"


class StockStatus(IntEnum):
    NORMAL = 0
    SUSPENDED = 1
    HALTED = 2
    RESUMED = 3
    DELISTED = 4
    RECOVERED = 5
    PENDING_LISTING = 6
    CIRCUIT_BREAKER = 7


class EntrustStatus(StrEnum):
    NO_REGISTER = "0"
    WAIT_TO_REGISTER = "1"
    HOST_REGISTERED = "2"
    WAIT_FOR_CANCEL = "3"
    WAIT_FOR_CANCEL_PARTIAL = "4"
    PARTIALLY_CANCELLED = "5"
    CANCELLED = "6"
    PARTIALLY_FILLED = "7"
    FILLED = "8"
    HOST_REJECT = "9"
    WAIT_FOR_MODIFY = "A"
    UNREGISTERED = "B"
    REGISTERING = "C"
    REVOKE_CANCEL = "D"
    WAIT_FOR_CONFIRMING = "W"
    PRE_FILLED = "X"
    WAIT_FOR_MODIFY_PARTIAL = "E"
    REJECT_PRE = "F"
    CANCELLED_PRE = "G"
    WAIT_FOR_REVIEW = "H"
    REVIEW_FAIL = "J"


OPEN_ENTRUST_STATUSES: frozenset[str] = frozenset(
    {
        EntrustStatus.NO_REGISTER,
        EntrustStatus.WAIT_TO_REGISTER,
        EntrustStatus.HOST_REGISTERED,
        EntrustStatus.WAIT_FOR_CANCEL,
        EntrustStatus.WAIT_FOR_CANCEL_PARTIAL,
        EntrustStatus.PARTIALLY_FILLED,
        EntrustStatus.WAIT_FOR_MODIFY,
        EntrustStatus.WAIT_FOR_CONFIRMING,
        EntrustStatus.WAIT_FOR_MODIFY_PARTIAL,
        EntrustStatus.WAIT_FOR_REVIEW,
    }
)


class RequestMsgType(IntEnum):
    HEART_BEAT = 0
    REQUEST = 1
    RESPONSE = 2
    NOTIFY = 3


class NotifyMsgType(IntEnum):
    TRS_STOCK_DELIVER = 0
    TRADE_STOCK_DELIVER = 1
    FUTURES_TRADE_STOCK_DELIVER = 2
    ORDER_BOOK = 20001
    BROKER_QUEUE = 20002
    BASIC_QOT = 20003
    TICKER = 20004


__all__ = [
    "ALL_ROUTES",
    "AUTH_STATUS_CODES",
    "AlgoActionType",
    "AlgoEntrustType",
    "AlgoSensitivity",
    "AlgoStrategySensitivityType",
    "AlgoStrategyType",
    "AlgoType",
    "ClientType",
    "CondStatus",
    "CondTrackType",
    "CycType",
    "DEFAULT_HOST",
    "DEFAULT_HTTP_PORT",
    "DEFAULT_MAX_PRICE_DEVIATION_PCT",
    "DEFAULT_READ_RETRIES",
    "DEFAULT_TCP_PORT",
    "DEFAULT_TIMEOUT",
    "DEFAULT_TRADE_AES_KEY",
    "DataType",
    "DepthBookType",
    "Direction",
    "EntrustBS",
    "EntrustBs",
    "EntrustStatus",
    "EntrustType",
    "ExRightFlag",
    "ExchangeType",
    "FUTURES_ROOT_DATA_TYPE",
    "FuturesEntrustBs",
    "FuturesEntrustType",
    "FuturesOrderOptions",
    "FuturesValidTimeType",
    "HQSubscribeTopicId",
    "MAX_TCP_BODY_LEN",
    "MUTATION_ROUTES",
    "MktTmType",
    "NotifyMsgType",
    "OPEN_ENTRUST_STATUSES",
    "OptionPriceFlag",
    "OptionType",
    "QueryType",
    "RateType",
    "RequestMsgType",
    "Routes",
    "SessionType",
    "StatusCode",
    "StockStatus",
    "TCP_HEADER_FLAG",
    "TCP_HEADER_FMT",
    "TCP_HEADER_SIZE",
    "TRANSIENT_STATUS_CODES",
    "VALIDATION_STATUS_CODES",
]
