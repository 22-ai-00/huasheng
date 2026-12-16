"""Reusable in-process HTTP + TCP/Protobuf Mock Huasheng Gateway for offline tests."""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa

from huasheng.constants import NotifyMsgType, RequestMsgType, Routes
from huasheng.push import (
    BasicQotMsg,
    BasicQotNotifyMsg,
    BrokerMsg,
    BrokerNotifyMsg,
    FutureBasicQotExDataMsg,
    OptionBasicQotExDataMsg,
    OrderBookFullNotifyMsg,
    OrderBookMsg,
    PBNotifyMsg,
    SecurityMsg,
    TickerMsg,
    TickerNotifyMsg,
    TradeStockDeliverNotifyMsg,
    pack_frame,
    unpack_header,
)


@dataclass
class RecordedHttpRequest:
    """Single HTTP POST request captured by MockGateway."""

    route: str
    timeout_sec: int | None
    params: dict[str, Any]
    raw_body: dict[str, Any]
    headers: dict[str, str]


@dataclass
class MockHttpBehavior:
    """Configurable per-request response behavior for MockGateway HTTP endpoints."""

    payload: dict[str, Any] | None = None
    status_code: int = 200
    ok: bool = True
    err: str = ""
    data: Any = None
    delay_sec: float = 0.0
    drop_connection: bool = False


HttpHandlerFn = Callable[[RecordedHttpRequest], MockHttpBehavior | dict[str, Any]]


def generate_test_rsa_keypair() -> tuple[rsa.RSAPrivateKey, str]:
    """Generate an ephemeral test RSA keypair (never committed) and PEM public key."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    public_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    return private_key, public_pem


def sign_sha1_rsa(private_key: rsa.RSAPrivateKey, data: bytes) -> bytes:
    """Sign raw payload bytes using SHA1WithRSA (PKCS#1 v1.5)."""
    return private_key.sign(data, asym_padding.PKCS1v15(), hashes.SHA1())


def build_default_route_responses() -> dict[str, Any]:
    """Return realistic official wire `data` payloads for all 54 Huasheng HTTP routes.

    Covers all documented response container conventions:
    - nested `data.data`
    - flat `data`
    - domain-named containers (`basicQot`, `kline`, `timeShare`, `ticker`,
      `orderBookAskList`/`BidList`, `brokerAskList`/`BidList`, `fundInfo`,
      `holdsList`, `productInfoVos`, `algoOrderList`, `entrustId`,
      `expireDate`, `optionCode`, `securityCodes`)
    - list responses
    """
    return {
        # A. Common & FX (1)
        Routes.HS_QUERY_RATE_LIST: {
            "HKD": {"HKD": "1.0000", "USD": "0.1282", "CNY": "0.9259"},
            "USD": {"HKD": "7.8000", "USD": "1.0000", "CNY": "7.2200"},
            "CNY": {"HKD": "1.0800", "USD": "0.1385", "CNY": "1.0000"},
        },
        # B. Trade Session & Push Control (4)
        Routes.TRADE_LOGIN: {
            "sessionId": "mock-session-001",
            "loginTime": "2026-12-10 09:30:00",
        },
        Routes.TRADE_LOGOUT: {"status": "logged_out"},
        Routes.TRADE_SUBSCRIBE: {"subscribed": True},
        Routes.TRADE_UNSUBSCRIBE: {"unsubscribed": True},
        # C. Account, Funds, Positions & Cash Flow (4)
        Routes.TRADE_QUERY_MARGIN_FUND_INFO: {
            "asset": "100000.00",
            "enableBalance": "85000.00",
            "fetchBalance": "50000.00",
            "frozenBalance": "15000.00",
            "marketValue": "0.00",  # Intentionally unreliable per official docs
            "holdsBalance": "0.00",
            "currency": "HKD",
            "exchangeType": "K",
        },
        Routes.TRADE_QUERY_HOLDS_LIST: {
            "holdsList": [
                {
                    "stockCode": "00700.HK",
                    "stockName": "TENCENT",
                    "exchangeType": "K",
                    "currentAmount": "100",
                    "enableAmount": "100",
                    "costPrice": "380.00",
                    "lastPrice": "0.00",  # Unreliable in holds per docs
                    "marketValue": "0.00",
                    "incomeBalance": "0.00",
                    "incomeRatio": "0.00",
                    "currency": "HKD",
                }
            ]
        },
        Routes.TRADE_QUERY_REAL_FUND_JOUR_LIST: [
            {
                "serialNo": "FJ-1001",
                "businessName": "Stock Buy",
                "occurBalance": "-40000.00",
                "postBalance": "60000.00",
                "currency": "HKD",
                "businessDate": "20261210",
            }
        ],
        Routes.TRADE_QUERY_HISTORY_FUND_JOUR_LIST: {
            "data": [
                {
                    "serialNo": "FJ-0901",
                    "businessName": "Deposit",
                    "occurBalance": "100000.00",
                    "postBalance": "100000.00",
                    "currency": "HKD",
                    "businessDate": "20261201",
                }
            ]
        },
        # D. Stock / Option Orders, Margin & Pre-Trade Queries (16)
        Routes.TRADE_ENTRUST: {
            "data": {
                "entrustNo": "E-10001",
                "entrustId": "E-10001",
                "stockCode": "00700.HK",
            }
        },
        Routes.TRADE_CANCEL_ENTRUST: {
            "data": {
                "entrustId": "E-10001",
                "status": "cancelled",
            }
        },
        Routes.TRADE_BATCH_CANCEL_ENTRUST: {
            "successEntrustId": ["E-10001", "E-10002"],
            "failCancelEntrust": [],
        },
        Routes.TRADE_CHANGE_ENTRUST: {
            "data": {
                "entrustId": "E-10001",
                "entrustPrice": "405.00",
                "entrustAmount": "100",
            }
        },
        Routes.TRADE_QUERY_MAX_AVAILABLE_ASSET: {
            "data": {
                "longOpenAvailable": "200",
                "longCloseAvailable": "100",
                "shortOpenAvailable": "0",
                "shortCloseAvailable": "0",
                "enableBalance": "85000.00",
                "enableAmount": "100",
            }
        },
        Routes.TRADE_QUERY_REAL_ENTRUST_LIST: {
            "data": [
                {
                    "entrustId": "E-10001",
                    "entrustNo": "E-10001",
                    "stockCode": "00700.HK",
                    "stockName": "TENCENT",
                    "exchangeType": "K",
                    "entrustBs": "1",
                    "entrustType": "3",
                    "entrustPrice": "400.00",
                    "entrustAmount": "100",
                    "businessAmount": "0",
                    "entrustStatus": "2",
                    "sessionType": "0",
                }
            ]
        },
        Routes.TRADE_QUERY_HISTORY_ENTRUST_LIST: {
            "data": [
                {
                    "entrustId": "E-09001",
                    "entrustNo": "E-09001",
                    "stockCode": "00700.HK",
                    "exchangeType": "K",
                    "entrustBs": "1",
                    "entrustType": "3",
                    "entrustPrice": "380.00",
                    "entrustAmount": "100",
                    "businessAmount": "100",
                    "entrustStatus": "8",
                    "entrustDate": "20261201",
                }
            ]
        },
        Routes.TRADE_QUERY_REAL_DELIVER_LIST: {
            "data": [
                {
                    "businessNo": "D-10001",
                    "entrustId": "E-10001",
                    "stockCode": "00700.HK",
                    "exchangeType": "K",
                    "entrustBs": "1",
                    "businessPrice": "400.00",
                    "businessAmount": "100",
                    "businessTime": "09:35:00",
                }
            ]
        },
        Routes.TRADE_QUERY_HISTORY_DELIVER_LIST: {
            "data": [
                {
                    "businessNo": "D-09001",
                    "entrustId": "E-09001",
                    "stockCode": "00700.HK",
                    "exchangeType": "K",
                    "entrustBs": "1",
                    "businessPrice": "380.00",
                    "businessAmount": "100",
                    "businessDate": "20261201",
                }
            ]
        },
        Routes.TRADE_QUERY_REAL_COND_ORDER_LIST: [
            {
                "condOrderId": "C-1001",
                "stockCode": "AAPL",
                "exchangeType": "P",
                "entrustBs": "2",
                "entrustType": "33",
                "condTrackType": "2",
                "condValue": "210.00",
                "entrustAmount": "10",
                "condStatus": 1,
            }
        ],
        Routes.TRADE_QUERY_HISTORY_COND_ORDER_LIST: [
            {
                "condOrderId": "C-0901",
                "stockCode": "AAPL",
                "exchangeType": "P",
                "entrustBs": "2",
                "entrustType": "31",
                "condTrackType": "2",
                "condValue": "250.00",
                "entrustAmount": "10",
                "condStatus": 2,
            }
        ],
        Routes.TRADE_QUERY_BEFORE_AND_AFTER_SUPPORT: {"data": "1"},
        Routes.TRADE_QUERY_MARGIN_FULL_INFO: {
            "stockCode": "00700.HK",
            "exchangeType": "K",
            "isMargin": True,
            "marginRatio": "0.35",
            "shortRatio": "0.50",
        },
        Routes.TRADE_QUERY_BUY_AMOUNT: {
            "enableBuyAmount": "200",
            "cashBuyAmount": "150",
        },
        Routes.TRADE_QUERY_SELL_AMOUNT: {
            "enableSellAmount": "100",
        },
        Routes.TRADE_QUERY_STOCK_SHORT_INFO: {
            "stockCode": "AAPL",
            "shortPoolRemain": "5000",
            "shortRate": "0.015",
            "supportShort": True,
        },
        # E. Algo Trading (7)
        Routes.ALGO_ADD_ORDER: {
            "data": {
                "algoOrderId": "A-1001",
                "status": "1",
            }
        },
        Routes.ALGO_CANCEL_ORDER: {"data": {"algoOrderId": "A-1001", "status": "cancelled"}},
        Routes.ALGO_CANCEL_ENTRUST: {
            "data": {"algoOrderId": "A-1001", "entrustId": "AE-1", "status": "cancelled"}
        },
        Routes.ALGO_CHANGE_ORDER: {
            "data": {"algoOrderId": "A-1001", "entrustAmount": "500"}
        },
        Routes.ALGO_ACTION_ORDER: {"data": {"algoOrderId": "A-1001", "action": "2"}},
        Routes.ALGO_QUERY_ORDER_LIST: {
            "algoOrderList": [
                {
                    "algoOrderId": "A-1001",
                    "exchangeType": "K",
                    "stockCode": "00700.HK",
                    "strategyType": "1",
                    "entrustBs": "1",
                    "entrustAmount": "500",
                    "entrustPrice": "400.00",
                    "status": "1",
                }
            ]
        },
        Routes.ALGO_QUERY_ENTRUST_ID_LIST: {
            "entrustId": ["AE-1001", "AE-1002"],
        },
        # F. Futures Trading (11)
        Routes.FUTURES_QUERY_FUND_INFO: {
            "fundInfo": {
                "currency": "HKD",
                "availableBalance": "120000.00",
                "netAssets": "150000.00",
                "initialMargin": "30000.00",
            }
        },
        Routes.FUTURES_QUERY_HOLDS_LIST: {
            "fundInfo": {
                "currency": "HKD",
                "availableBalance": "120000.00",
            },
            "holdsList": [
                {
                    "stockCode": "HSI2506.HK",
                    "holdBs": "1",
                    "holdAmount": "2",
                    "avgPrice": "20100.0",
                }
            ],
        },
        Routes.FUTURES_QUERY_MAX_BUY_SELL_AMOUNT: {
            "stockCode": "HSI2506.HK",
            "maxBuyAmount": "5",
            "maxSellAmount": "5",
        },
        Routes.FUTURES_QUERY_PRODUCT_INFO: {
            "productInfoVos": [
                {
                    "prodCode": "HSI2506.HK",
                    "instCode": "HSI",
                    "stockCode": "HSI2506.HK",
                    "productName": "HSI Futures Jun 2025",
                    "lotSize": 1,
                    "decInPrice": 0,
                    "contractSize": "50",
                    "expiryDate": "20250627",
                    "isSupportT1": 1,
                }
            ]
        },
        Routes.FUTURES_ENTRUST: {
            "data": {"entrustId": "FE-1001", "stockCode": "HSI2506.HK"}
        },
        Routes.FUTURES_CANCEL_ENTRUST: {
            "data": {"entrustId": "FE-1001", "status": "cancelled"}
        },
        Routes.FUTURES_MODIFY_ENTRUST: {
            "data": {"entrustId": "FE-1001", "entrustPrice": "20150.0", "entrustAmount": "2"}
        },
        Routes.FUTURES_QUERY_REAL_ENTRUST_LIST: {
            "data": [
                {
                    "entrustId": "FE-1001",
                    "stockCode": "HSI2506.HK",
                    "entrustBs": "1",
                    "entrustType": "0",
                    "entrustPrice": "20100.0",
                    "entrustAmount": "2",
                    "entrustStatus": "2",
                }
            ]
        },
        Routes.FUTURES_QUERY_HISTORY_ENTRUST_LIST: {
            "data": [
                {
                    "entrustId": "FE-0901",
                    "stockCode": "HSI2506.HK",
                    "entrustBs": "1",
                    "entrustPrice": "20000.0",
                    "entrustAmount": "1",
                    "entrustStatus": "8",
                }
            ]
        },
        Routes.FUTURES_QUERY_REAL_DELIVER_LIST: {
            "data": [
                {
                    "businessNo": "FD-1001",
                    "entrustId": "FE-1001",
                    "stockCode": "HSI2506.HK",
                    "entrustBs": "1",
                    "businessPrice": "20100.0",
                    "businessAmount": "1",
                }
            ]
        },
        Routes.FUTURES_QUERY_HISTORY_DELIVER_LIST: {
            "data": [
                {
                    "businessNo": "FD-0901",
                    "entrustId": "FE-0901",
                    "stockCode": "HSI2506.HK",
                    "entrustBs": "1",
                    "businessPrice": "20000.0",
                    "businessAmount": "1",
                }
            ]
        },
        # G. Market Data Pull & Subscription (11)
        Routes.HQ_BASIC_QOT: {
            "basicQot": [
                {
                    "security": {"dataType": 10000, "code": "00700.HK"},
                    "isSuspended": False,
                    "openPrice": 398.0,
                    "highPrice": 405.0,
                    "lowPrice": 396.0,
                    "lastPrice": 400.0,
                    "lastClosePrice": 395.0,
                    "priceSpread": 0.2,
                    "volume": 12500000,
                    "turnover": 5000000000.0,
                    "turnoverRate": 0.45,
                    "amplitude": 2.28,
                    "secStatus": 0,
                    "lotSize": 100,
                    "tradeTime": "2026-12-10 15:59:00",
                    "mktTmType": 0,
                }
            ]
        },
        Routes.HQ_ORDER_BOOK: {
            "security": {"dataType": 10000, "code": "00700.HK"},
            "orderBookAskList": [
                {"level": 1, "price": 400.2, "volume": 500, "orederCount": 3, "brokeId": ""}
            ],
            "orderBookBidList": [
                {"level": 1, "price": 400.0, "volume": 800, "orederCount": 5, "brokeId": ""}
            ],
        },
        Routes.HQ_KL: {
            "security": {"dataType": 10000, "code": "00700.HK"},
            "kline": [
                {
                    "date": "20261210",
                    "openPrice": 398.0,
                    "highPrice": 405.0,
                    "lowPrice": 396.0,
                    "closePrice": 400.0,
                    "lastClosePrice": 395.0,
                    "volume": 12500000,
                    "turnover": 5000000000.0,
                    "timestamp": 1796889600,
                    "time": "16:00:00",
                }
            ],
        },
        Routes.HQ_TIME_SHARE: {
            "security": {"dataType": 10000, "code": "00700.HK"},
            "timeShare": [
                {
                    "time": "09:30",
                    "price": 398.0,
                    "lastClosePrice": 395.0,
                    "avgPrice": 398.0,
                    "volume": 100000,
                    "turnover": 39800000.0,
                }
            ],
        },
        Routes.HQ_TICKER: {
            "security": {"dataType": 10000, "code": "00700.HK"},
            "ticker": [
                {
                    "time": "15:59:00",
                    "side": 1,
                    "price": 400.0,
                    "volume": 200,
                    "turnover": 80000.0,
                    "type": 0,
                    "timestamp": 1796889540,
                    "mktTmType": 0,
                }
            ],
        },
        Routes.HQ_BROKER: {
            "security": {"dataType": 10000, "code": "00700.HK"},
            "brokerAskList": [
                {"level": 1, "item": "1430", "type": 1, "name": "MORGAN STANLEY"}
            ],
            "brokerBidList": [
                {"level": 1, "item": "6998", "type": 1, "name": "CHINA INNOVATION"}
            ],
        },
        Routes.HQ_US_OPTION_CHAIN_EXPIRE_DATE: {
            "expireDate": ["2026/12/18", "2027/01/15"],
        },
        Routes.HQ_US_OPTION_CHAIN_CODE: {
            "optionCode": ["AAPL261218C2200000", "AAPL261218P2200000"],
        },
        Routes.HQ_US_OVERNIGHT_TRADE_CODES: {
            "securityCodes": ["AAPL", "TSLA"]
        },
        Routes.HQ_SUBSCRIBE: {"subscribed": True},
        Routes.HQ_UNSUBSCRIBE: {"unsubscribed": True},
    }


def make_sample_notify_payload(notify_msg_type: int) -> Any:
    """Construct a realistic Protobuf payload message for a given NotifyMsgType."""
    if notify_msg_type == int(NotifyMsgType.BASIC_QOT):
        sec = SecurityMsg(dataType=10000, code="00700.HK")
        fut = FutureBasicQotExDataMsg(
            expiryDate="",
            expiryDateDistance=0,
            preSettle="",
            openInterest="",
            preOpenInterest="",
            dailyIncrement="",
            multiplier="",
            mainContractCode="",
        )
        opt = OptionBasicQotExDataMsg(strikePrice="")
        qot = BasicQotMsg(
            security=sec,
            isSuspended=False,
            openPrice=398.0,
            highPrice=405.0,
            lowPrice=396.0,
            lastPrice=401.2,
            lastClosePrice=395.0,
            priceSpread=0.2,
            volume=15000000,
            turnover=6000000000.0,
            turnoverRate=0.5,
            amplitude=2.28,
            secStatus=0,
            listTime="2004-06-16",
            futureExData=fut,
            optionExData=opt,
            lotSize=100,
            tradeTime="2026-12-10 15:59:59",
            marketTime="15:59:59",
            stockStatus="0",
            volumeStr="15.0M",
            mktTmType=0,
        )
        return BasicQotNotifyMsg(security=sec, basicQot=qot)

    if notify_msg_type == int(NotifyMsgType.ORDER_BOOK):
        sec = SecurityMsg(dataType=10000, code="00700.HK")
        entries = [
            OrderBookMsg(level=1, price=401.0, volume=500, orederCount=2, brokeId=""),
            OrderBookMsg(level=2, price=400.8, volume=1000, orederCount=4, brokeId=""),
        ]
        return OrderBookFullNotifyMsg(security=sec, side=1, orderBookList=entries, mktTmType=0)

    if notify_msg_type == int(NotifyMsgType.BROKER_QUEUE):
        sec = SecurityMsg(dataType=10000, code="00700.HK")
        brokers = [
            BrokerMsg(level=1, item="1430", type=1, name="MORGAN STANLEY"),
            BrokerMsg(level=2, item="6998", type=1, name="CHINA INNOVATION"),
        ]
        return BrokerNotifyMsg(security=sec, side=1, brokerList=brokers)

    if notify_msg_type == int(NotifyMsgType.TICKER):
        sec = SecurityMsg(dataType=20000, code="AAPL")
        tkr = TickerMsg(
            time="10:15:30",
            side=1,
            price=225.5,
            volume=100,
            turnover=22550.0,
            type=0,
            timestamp=1796897730,
            mktTmType=1,
        )
        return TickerNotifyMsg(security=sec, ticker=tkr)

    if notify_msg_type in (
        int(NotifyMsgType.TRADE_STOCK_DELIVER),
        int(NotifyMsgType.FUTURES_TRADE_STOCK_DELIVER),
    ):
        is_fut = notify_msg_type == int(NotifyMsgType.FUTURES_TRADE_STOCK_DELIVER)
        return TradeStockDeliverNotifyMsg(
            fundAccount="FA-10001",
            stockCode="HSI2506.HK" if is_fut else "00700.HK",
            stockName="HSI Futures" if is_fut else "TENCENT",
            entrustBs="1",
            businessPrice="20100.0" if is_fut else "400.00",
            businessAmount="1" if is_fut else "100",
            businessDate="20261210",
            businessTime="10:00:05",
            exchangeType="K",
            entrustStatus="8",
            clientId="CLIENT-1",
            entrustNo="FE-1001" if is_fut else "E-10001",
            sumBusinessAmount="1" if is_fut else "100",
            sumBusinessBalance="20100.0" if is_fut else "40000.00",
            originalAmount="1" if is_fut else "100",
            originalPrice="20100.0" if is_fut else "400.00",
            leftAmount="0",
            entrustPrice="20100.0" if is_fut else "400.00",
            entrustAmount="1" if is_fut else "100",
            recordNo="1",
            remark="mock fill",
            matchNo="M-9001",
        )

    raise ValueError(f"Unsupported NotifyMsgType for sample payload: {notify_msg_type}")


def build_raw_notify_frame(
    notify_msg_type: int,
    *,
    type_url: str = "type.googleapis.com/UnknownLegacy",
    raw_value: bytes = b"\x08\x01",
    notify_id: str = "legacy-0",
    notify_time: int = 1796889600,
    serial_no: int = 1,
    sign_fn: Callable[[bytes], bytes] | None = None,
) -> bytes:
    """Build a raw PBNotify frame with custom notifyMsgType and raw Any payload."""
    pb_notify = PBNotifyMsg()
    pb_notify.notifyMsgType = int(notify_msg_type)
    pb_notify.notifyId = notify_id
    pb_notify.notifyTime = int(notify_time)
    pb_notify.payload.type_url = type_url
    pb_notify.payload.value = raw_value
    body = pb_notify.SerializeToString()
    sig = sign_fn(body) if sign_fn is not None else b""
    return pack_frame(
        int(RequestMsgType.NOTIFY),
        body,
        serial_no=serial_no,
        body_sha1=sig,
    )


class _MockHttpServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], gateway: MockGateway) -> None:
        self.gateway = gateway
        super().__init__(server_address, _MockHttpHandler)


class _MockHttpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        gateway: MockGateway = self.server.gateway  # type: ignore[attr-defined]
        content_len = int(self.headers.get("Content-Length", "0") or "0")
        raw_bytes = self.rfile.read(content_len) if content_len > 0 else b"{}"
        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except ValueError:
            body = {}

        route = self.path.split("?", 1)[0]
        rec = RecordedHttpRequest(
            route=route,
            timeout_sec=body.get("timeout_sec"),
            params=body.get("params") if isinstance(body.get("params"), dict) else {},
            raw_body=body if isinstance(body, dict) else {},
            headers={k.lower(): v for k, v in self.headers.items()},
        )
        behavior = gateway._handle_http_request(rec)

        if behavior.delay_sec > 0:
            time.sleep(behavior.delay_sec)

        if behavior.drop_connection:
            with contextlib.suppress(OSError):
                self.connection.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                self.connection.close()
            return

        if behavior.payload is not None:
            resp_obj = behavior.payload
        else:
            resp_obj = {
                "ok": behavior.ok,
                "err": behavior.err,
                "data": {} if behavior.data is None else behavior.data,
            }

        encoded = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
        with contextlib.suppress(OSError):
            self.send_response(behavior.status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)


class MockGateway:
    """In-process HTTP + TCP/Protobuf Mock Huasheng Gateway on ephemeral loopback ports."""

    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self._lock = threading.Lock()
        self.requests: list[RecordedHttpRequest] = []
        self._default_data: dict[str, Any] = build_default_route_responses()
        self._route_queues: dict[str, deque[MockHttpBehavior | HttpHandlerFn]] = defaultdict(deque)
        self._route_handlers: dict[str, HttpHandlerFn] = {}

        self._http_server = _MockHttpServer((self.host, 0), self)
        self.http_port = int(self._http_server.server_address[1])
        self._http_thread = threading.Thread(
            target=self._http_server.serve_forever,
            name="mock-gateway-http",
            daemon=True,
        )

        # TCP push server state
        self._tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._tcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._tcp_sock.bind((self.host, 0))
        self._tcp_sock.listen(16)
        self._tcp_sock.settimeout(0.2)
        self.tcp_port = int(self._tcp_sock.getsockname()[1])

        self._tcp_stop = threading.Event()
        self._tcp_clients: list[socket.socket] = []
        self._tcp_connected_event = threading.Event()
        self.received_tcp_frames: list[tuple[int, int, bytes]] = []
        self._queued_tcp_chunks: deque[tuple[bytes, int, float]] = deque()
        self._tcp_accept_thread = threading.Thread(
            target=self._tcp_accept_loop,
            name="mock-gateway-tcp-accept",
            daemon=True,
        )

        self.rsa_private_key, self.rsa_public_key_pem = generate_test_rsa_keypair()

    def start(self) -> MockGateway:
        self._http_thread.start()
        self._tcp_accept_thread.start()
        return self

    def close(self) -> None:
        self._tcp_stop.set()
        with contextlib.suppress(OSError):
            self._tcp_sock.close()
        with self._lock:
            for cli in self._tcp_clients:
                with contextlib.suppress(OSError):
                    cli.shutdown(socket.SHUT_RDWR)
                with contextlib.suppress(OSError):
                    cli.close()
            self._tcp_clients.clear()
        self._http_server.shutdown()
        self._http_server.server_close()
        self._http_thread.join(timeout=2.0)
        self._tcp_accept_thread.join(timeout=2.0)

    def __enter__(self) -> MockGateway:
        return self.start()

    def __exit__(self, *args: object) -> None:
        self.close()

    # --- HTTP configuration & inspection ---

    def reset(self) -> None:
        with self._lock:
            self.requests.clear()
            self._route_queues.clear()
            self._route_handlers.clear()
            self._default_data = build_default_route_responses()
            self.received_tcp_frames.clear()
            self._queued_tcp_chunks.clear()

    def set_route_data(self, route: str, data: Any) -> None:
        with self._lock:
            self._default_data[route] = data

    def set_route_handler(self, route: str, handler: HttpHandlerFn) -> None:
        with self._lock:
            self._route_handlers[route] = handler

    def enqueue_response(
        self,
        route: str,
        *,
        data: Any = None,
        ok: bool = True,
        err: str = "",
        status_code: int = 200,
        delay_sec: float = 0.0,
        drop_connection: bool = False,
        payload: dict[str, Any] | None = None,
    ) -> None:
        behavior = MockHttpBehavior(
            payload=payload,
            status_code=status_code,
            ok=ok,
            err=err,
            data=data,
            delay_sec=delay_sec,
            drop_connection=drop_connection,
        )
        with self._lock:
            self._route_queues[route].append(behavior)

    def requests_for(self, route: str) -> list[RecordedHttpRequest]:
        with self._lock:
            return [r for r in self.requests if r.route == route]

    def _resolve_canonical_route(self, route: str) -> str:
        if route in self._default_data:
            return route
        for suffix in ("RequestMsgType", "Request"):
            if route.endswith(suffix):
                base = route[: -len(suffix)]
                if base in self._default_data:
                    return base
        return route

    def _handle_http_request(self, rec: RecordedHttpRequest) -> MockHttpBehavior:
        with self._lock:
            self.requests.append(rec)
            norm = self._resolve_canonical_route(rec.route)
            q = self._route_queues.get(rec.route) or self._route_queues.get(norm)
            if q:
                item = q.popleft()
                if callable(item):
                    res = item(rec)
                    return res if isinstance(res, MockHttpBehavior) else MockHttpBehavior(data=res)
                return item

            handler = self._route_handlers.get(rec.route) or self._route_handlers.get(norm)
            if handler is not None:
                res = handler(rec)
                return res if isinstance(res, MockHttpBehavior) else MockHttpBehavior(data=res)

            if norm in self._default_data:
                return MockHttpBehavior(ok=True, err="", data=self._default_data[norm])

            return MockHttpBehavior(
                ok=False,
                err=f"1009 unknown route {rec.route}",
                data={},
            )

    # --- TCP push server helpers ---

    def queue_tcp_frame(
        self,
        frame_bytes: bytes,
        *,
        chunk_size: int = 0,
        chunk_delay: float = 0.0,
    ) -> None:
        """Queue a frame to be pushed immediately upon client connection (or next flush)."""
        with self._lock:
            clients = list(self._tcp_clients)
            if not clients:
                self._queued_tcp_chunks.append((frame_bytes, chunk_size, chunk_delay))
                return
        for cli in clients:
            self._send_chunks(cli, frame_bytes, chunk_size=chunk_size, chunk_delay=chunk_delay)

    def send_tcp_frame(
        self,
        frame_bytes: bytes,
        *,
        chunk_size: int = 0,
        chunk_delay: float = 0.0,
    ) -> None:
        """Wait briefly for a client if needed and push a frame (optionally fragmented)."""
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with self._lock:
                clients = list(self._tcp_clients)
            if clients:
                for cli in clients:
                    self._send_chunks(
                        cli, frame_bytes, chunk_size=chunk_size, chunk_delay=chunk_delay
                    )
                return
            time.sleep(0.01)
        raise RuntimeError("No TCP push client connected within 2.0s")

    def wait_for_tcp_client(self, timeout: float = 2.0) -> bool:
        return self._tcp_connected_event.wait(timeout=timeout)

    def sign_body(self, body: bytes) -> bytes:
        return sign_sha1_rsa(self.rsa_private_key, body)

    def _send_chunks(
        self,
        sock: socket.socket,
        data: bytes,
        *,
        chunk_size: int = 0,
        chunk_delay: float = 0.0,
    ) -> None:
        if chunk_size <= 0 or chunk_size >= len(data):
            sock.sendall(data)
            return
        for idx in range(0, len(data), chunk_size):
            sock.sendall(data[idx : idx + chunk_size])
            if chunk_delay > 0:
                time.sleep(chunk_delay)

    def _tcp_accept_loop(self) -> None:
        while not self._tcp_stop.is_set():
            try:
                client_sock, _ = self._tcp_sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break

            client_sock.settimeout(0.2)
            with self._lock:
                self._tcp_clients.append(client_sock)
                queued = list(self._queued_tcp_chunks)
                self._queued_tcp_chunks.clear()
            self._tcp_connected_event.set()

            for frame_bytes, chunk_size, chunk_delay in queued:
                with contextlib.suppress(OSError):
                    self._send_chunks(
                        client_sock,
                        frame_bytes,
                        chunk_size=chunk_size,
                        chunk_delay=chunk_delay,
                    )

            reader = threading.Thread(
                target=self._tcp_client_reader,
                args=(client_sock,),
                name="mock-gateway-tcp-client-reader",
                daemon=True,
            )
            reader.start()

    def _tcp_client_reader(self, client_sock: socket.socket) -> None:
        buf = bytearray()
        while not self._tcp_stop.is_set():
            try:
                chunk = client_sock.recv(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            while len(buf) >= 151:
                header = unpack_header(bytes(buf[:151]))
                total = 151 + header.body_len
                if len(buf) < total:
                    break
                body = bytes(buf[151:total])
                del buf[:total]
                with self._lock:
                    self.received_tcp_frames.append((header.msg_type, header.serial_no, body))
        with self._lock, contextlib.suppress(ValueError):
            self._tcp_clients.remove(client_sock)
        with contextlib.suppress(OSError):
            client_sock.close()


__all__ = [
    "MockGateway",
    "MockHttpBehavior",
    "RecordedHttpRequest",
    "build_default_route_responses",
    "build_raw_notify_frame",
    "generate_test_rsa_keypair",
    "make_sample_notify_payload",
    "sign_sha1_rsa",
]
