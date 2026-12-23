# Huasheng (华盛通) Official OpenAPI Coverage Matrix

**Coverage Summary:** **54 / 54** Official HTTP Endpoints (`100%`) · **6 / 6** Active TCP Protobuf Push Types (+ graceful handling for legacy `TrsStockDeliverMsgType = 0`) · **High-Level Convenience Services** (`MarketService`, `PortfolioService`, `TradingService`).

---

## 1. Official Reference Sources

All protocols, routes, enums, wire fields, and cryptographic parameters in this repository are derived strictly from official Huasheng OpenAPI materials:

1. **Official Huasheng OpenAPI Documentation (VuePress v1.7.1, 65 pages):** <http://quant-open.hstong.com/api-docs/>
2. **Official Gateway CLI/GUI v2.4.1 Documentation:**
   - <http://quant-open.hstong.com/api-docs/quick-start/command-line-download.html>
   - <http://quant-open.hstong.com/api-docs/quick-start/openapi-sdk-download.html>
3. **Official Python SDK v2.3.0 (`py-hs-gateway-api-release-v2.3.0_20251023`):** Official Huasheng OpenAPI Python distribution
4. **Official Protobuf Definitions v2.2.0:** Official Huasheng OpenAPI PB definitions (`HSOpenAPIGateway` push schema)

---

## 2. Gateway Architecture, Auth & Wire Protocol Specifications

### 2.1 Gateway-Mediated Architecture (`HSOpenAPIGateway` v2.4.1)

Huasheng OpenAPI requires a locally or self-hosted `HSOpenAPIGateway` process:

- **Upstream Connection (managed by Gateway):**
  - Production domain: `https://openapi.hstong.com`
  - Daily/Test domain: `https://openapi-daily.hstong.com`
  - Authentication: Unencrypted **RSA 1024-bit PKCS#8** client private key + platform SPKI public key (`platPubKeyPath`), one-time device binding (`HsOpenAPIDeviceBind` or Gateway first-run SMS), and Gateway-managed 3-hour sliding device token lifecycle.
  - Mapping: One developer account maps 1:1 to one Huasheng ID and its underlying securities/futures account.
- **Local Interfaces (consumed by `huasheng` SDK & CLI):**
  - **HTTP JSON RPC:** `http://127.0.0.1:11111` (`POST` only, `Content-Type: application/json; charset=utf-8`).
  - **TCP Binary + Protobuf Push:** `127.0.0.1:11112`.

### 2.2 Trade Login Gate & Encryption (`POST /trade/TradeLogin`)

- **Mandatory Gate:** Both trading routes and real-time market data routes require an active `TradeLogin` session (`trading-login.html`).
- **Encryption Spec:** `params.password` is encrypted with **AES-128-ECB + PKCS7 padding**, Base64-encoded:
  - Documented default AES key (Base64): `m+qS04/2CH1OweCnmXZ3TDZkCQS+hBzY` (16 bytes decoded; configurable via `HUASHENG_TRADE_AES_KEY`).
  - Official test vector: plaintext `"123456"` → `"W1U8iZIppSE+mBMtzy9vZQ=="`.

### 2.3 HTTP JSON Protocol & Upstream Error Codes

- **Request:** `{"timeout_sec": 10, "params": { ... }}`
- **Response:** `{"ok": true, "err": "", "data": { ... }}`
- **Documented Upstream Numeric Error Codes:**
  - `0000`: Success
  - `1002`: Signature error
  - `1007`: Duplicate submission
  - `1011`: Service busy (eligible for read retry)
  - `1012`: User not logged in (`AuthError`, CLI exit `3`)
  - `1015`: Interface call timeout (eligible for read retry; raises `AmbiguousOrderError` on mutation)
  - `1016`: Invalid parameter (`ValidationError`, CLI exit `2`)
  - `1018`: Gateway reconnecting (eligible for read retry)

### 2.4 TCP Binary + Protobuf Push Protocol

- **Fixed 151-Byte Little-Endian Header** (`<2s1h2B2I128sBQ`):
  - `szHeaderFlag` (`2s`): `b"HS"`
  - `msgType` (`int16`): `0` = `HEART_BEAT`, `1` = `REQUEST`, `2` = `RESPONSE`, `3` = `NOTIFY`
  - `protoFmtType` (`uint8`): `0` = Protobuf
  - `protoVer` (`uint8`): `0`
  - `serialNo` (`uint32`): Monotonically increasing sequence number
  - `bodyLen` (`uint32`): Byte length of Protobuf body
  - `bodySHA1` (`128s`): `SHA1WithRSA` (PKCS#1 v1.5) signature over raw body bytes
  - `compressAlgorithm` (`uint8`): `0` = None
  - `reserved` (`uint64`): `0` or `1`
- **Body:** `PBNotify { NotifyMsgType notifyMsgType = 1; string notifyId = 2; uint64 notifyTime = 3; google.protobuf.Any payload = 4; }` (compiled via programmatic `FileDescriptorProto` in `src/huasheng/push.py` — zero `protoc` binary required).
- **Opt-In Signature Verification:** `verify_push_signature=True` (`HUASHENG_VERIFY_PUSH_SIG=true`) verifies `bodySHA1` against raw body bytes using the platform SPKI public key.

### 2.5 ADR-0003 Mutation Safety & Defensive Normalization

- **No-Auto-Retry on Mutations:** All 12 routes in `MUTATION_ROUTES` execute **at most 1 outbound HTTP attempt**. Timeouts/drops raise `AmbiguousOrderError` with reconciliation instructions instead of retrying blindly.
- **Defensive Response Unwrapping:** Handles nested `data.data` vs flat `data`, list-vs-single-dict doc ambiguity (`extract_list`), and domain-named response containers (`basicQot`, `kline`, `timeShare`, `ticker`, `orderBookAskList`/`BidList`, `brokerAskList`/`BidList`, `fundInfo`, `holdsList`, `productInfoVos`, `algoOrderList`, `entrustId`, `expireDate`, `optionCode`, `securityCodes`).
- **Official Quirks Resolved:**
  - `AlgoQueryOrderList` uses camelCase `exchangeType` and `stockCode` per official docs (fixing the snake_case bug in official Python SDK v2.3.0).
  - `PortfolioService` recomputes position `market_value`, `unrealized_pnl`, and `unrealized_pnl_pct` from live `/hq/BasicQot` quotes + `costPrice` + `currentAmount` because `TradeQueryHoldsList` / `TradeQueryMarginFundInfo` mark those fields as unreliable in official docs.

---

## 3. Complete HTTP Endpoint Coverage (54 / 54)

### A. Common & FX (1 / 1)

| # | Route | SDK Method | CLI Command | Mutation | Source | Status |
|---|---|---|---|---|---|---|
| 1 | `/hs/rate/queryList` | `client.common.query_rate_list(rate_type="0")` | `huasheng fx` | No | Official Docs + SDK v2.3.0 | Covered |

### B. Trade Session & Push Control (4 / 4)

| # | Route | SDK Method | CLI Command | Mutation | Source | Status |
|---|---|---|---|---|---|---|
| 2 | `/trade/TradeLogin` | `client.session.trade_login(password)` | `huasheng auth login` | No | Official Docs + SDK v2.3.0 | Covered |
| 3 | `/trade/TradeLogout` | `client.session.trade_logout()` | `huasheng auth logout` | No | Official Docs + SDK v2.3.0 | Covered |
| 4 | `/trade/TradeSubscribe` | `client.session.trade_subscribe()` | `huasheng stream watch --topics trade` | No | Official Docs + SDK v2.3.0 | Covered |
| 5 | `/trade/TradeUnsubscribe` | `client.session.trade_unsubscribe()` | `huasheng stream watch` (cleanup) | No | Official Docs + SDK v2.3.0 | Covered |

### C. Account, Funds, Positions & Cash Flow (4 / 4)

| # | Route | SDK Method | CLI Command | Mutation | Source | Status |
|---|---|---|---|---|---|---|
| 6 | `/trade/TradeQueryMarginFundInfo` | `client.account.query_margin_fund_info(exchange_type)` | `huasheng assets`, `huasheng portfolio` | No | Official Docs + SDK v2.3.0 | Covered |
| 7 | `/trade/TradeQueryHoldsList` | `client.account.query_holds_list(exchange_type=None)` | `huasheng positions`, `huasheng portfolio` | No | Official Docs + SDK v2.3.0 | Covered |
| 8 | `/trade/TradeQueryRealFundJourList` | `client.account.query_real_fund_jour_list(...)` | `huasheng cash-flow` | No | Official Docs + SDK v2.3.0 | Covered |
| 9 | `/trade/TradeQueryHistoryFundJourList` | `client.account.query_history_fund_jour_list(...)` | `huasheng cash-flow --start ... --end ...` | No | Official Docs + SDK v2.3.0 | Covered |

### D. Stock / Option Orders, Margin & Pre-Trade Queries (16 / 16)

| # | Route | SDK Method | CLI Command | Mutation (No Retry) | Source | Status |
|---|---|---|---|---|---|---|
| 10 | `/trade/TradeEntrust` | `client.orders.place_order(...)` | `huasheng order buy\|sell\|place\|take-profit\|stop-loss\|trailing-stop` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 11 | `/trade/TradeCancelEntrust` | `client.orders.cancel_order(...)` | `huasheng order cancel`, `cancel-all` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 12 | `/trade/TradeBatchCancelEntrust` | `client.orders.batch_cancel_orders(...)` | `huasheng order batch-cancel` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 13 | `/trade/TradeChangeEntrust` | `client.orders.modify_order(...)` | `huasheng order modify` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 14 | `/trade/TradeQueryMaxAvailableAsset` | `client.orders.query_max_available_asset(...)` | `huasheng max-qty` | No | Official Docs + SDK v2.3.0 | Covered |
| 15 | `/trade/TradeQueryRealEntrustList` | `client.orders.query_real_entrust_list(...)` | `huasheng order list` | No | Official Docs + SDK v2.3.0 | Covered |
| 16 | `/trade/TradeQueryHistoryEntrustList` | `client.orders.query_history_entrust_list(...)` | `huasheng order history` | No | Official Docs + SDK v2.3.0 | Covered |
| 17 | `/trade/TradeQueryRealDeliverList` | `client.orders.query_real_deliver_list(...)` | `huasheng order executions` | No | Official Docs + SDK v2.3.0 | Covered |
| 18 | `/trade/TradeQueryHistoryDeliverList` | `client.orders.query_history_deliver_list(...)` | `huasheng order executions --start ... --end ...` | No | Official Docs + SDK v2.3.0 | Covered |
| 19 | `/trade/TradeQueryRealCondOrderList` | `client.orders.query_real_cond_order_list(...)` | `huasheng order cond-list` | No | Official Docs + SDK v2.3.0 | Covered |
| 20 | `/trade/TradeQueryHistoryCondOrderList` | `client.orders.query_history_cond_order_list(...)` | `huasheng order cond-history` | No | Official Docs + SDK v2.3.0 | Covered |
| 21 | `/trade/TradeQueryBeforeAndAfterSupport` | `client.orders.query_before_and_after_support(...)` | `huasheng extended-support` | No | Official Docs + SDK v2.3.0 | Covered |
| 22 | `/trade/TradeQueryMarginFullInfo` | `client.orders.query_margin_full_info(...)` | `huasheng margin` | No | Official Docs + SDK v2.3.0 | Covered |
| 23 | `/trade/TradeQueryBuyAmount` | `client.orders.query_buy_amount(...)` | `huasheng raw /trade/TradeQueryBuyAmount` | No | Official SDK v2.3.0 (legacy/compat) | Covered |
| 24 | `/trade/TradeQuerySellAmount` | `client.orders.query_sell_amount(...)` | `huasheng raw /trade/TradeQuerySellAmount` | No | Official SDK v2.3.0 (legacy/compat) | Covered |
| 25 | `/trade/TradeQueryStockShortInfo` | `client.orders.query_stock_short_info(...)` | `huasheng short-info` | No | Official SDK v2.3.0 (legacy/compat) | Covered |

### E. Algo Trading (7 / 7)

| # | Route | SDK Method | CLI Command | Mutation (No Retry) | Source | Status |
|---|---|---|---|---|---|---|
| 26 | `/trade/AlgoAddOrder` | `client.algo.add_order(...)` | `huasheng algo place` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 27 | `/trade/AlgoCancelOrder` | `client.algo.cancel_order(...)` | `huasheng algo cancel` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 28 | `/trade/AlgoCancelEntrust` | `client.algo.cancel_sub_order(...)` | `huasheng algo cancel-sub` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 29 | `/trade/AlgoChangeOrder` | `client.algo.modify_order(...)` | `huasheng algo modify` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 30 | `/trade/AlgoActionOrder` | `client.algo.action_order(...)` | `huasheng algo action` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 31 | `/trade/AlgoQueryOrderList` | `client.algo.query_order_list(...)` | `huasheng algo list` | No | Official Docs + SDK v2.3.0 | Covered |
| 32 | `/trade/AlgoQueryEntrustIdList` | `client.algo.query_sub_order_id_list(...)` | `huasheng algo sub-orders` | No | Official Docs + SDK v2.3.0 | Covered |

### F. Futures Trading (11 / 11)

| # | Route | SDK Method | CLI Command | Mutation (No Retry) | Source | Status |
|---|---|---|---|---|---|---|
| 33 | `/trade/FuturesQueryFundInfo` | `client.futures.query_fund_info()` | `huasheng futures funds` | No | Official Docs + SDK v2.3.0 | Covered |
| 34 | `/trade/FuturesQueryHoldsList` | `client.futures.query_holds_list()` | `huasheng futures positions` | No | Official Docs + SDK v2.3.0 | Covered |
| 35 | `/trade/FuturesQueryMaxBuySellAmount` | `client.futures.query_max_buy_sell_amount(...)` | `huasheng futures max-qty` | No | Official Docs + SDK v2.3.0 | Covered |
| 36 | `/trade/FuturesQueryProductInfo` | `client.futures.query_product_info(...)` | `huasheng futures info` | No | Official Docs + SDK v2.3.0 | Covered |
| 37 | `/trade/FuturesEntrust` | `client.futures.place_order(...)` | `huasheng futures place` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 38 | `/trade/FuturesCancelEntrust` | `client.futures.cancel_order(...)` | `huasheng futures cancel` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 39 | `/trade/FuturesModifyEntrust` | `client.futures.modify_order(...)` | `huasheng futures modify` | **YES** | Official Docs + SDK v2.3.0 | Covered |
| 40 | `/trade/FuturesQueryRealEntrustList` | `client.futures.query_real_entrust_list()` | `huasheng futures orders` | No | Official Docs + SDK v2.3.0 | Covered |
| 41 | `/trade/FuturesQueryHistoryEntrustList` | `client.futures.query_history_entrust_list(...)` | `huasheng futures history-orders` | No | Official Docs + SDK v2.3.0 | Covered |
| 42 | `/trade/FuturesQueryRealDeliverList` | `client.futures.query_real_deliver_list()` | `huasheng futures executions` | No | Official Docs + SDK v2.3.0 | Covered |
| 43 | `/trade/FuturesQueryHistoryDeliverList` | `client.futures.query_history_deliver_list(...)` | `huasheng futures history-executions` | No | Official Docs + SDK v2.3.0 | Covered |

### G. Market Data Pull & Subscription (11 / 11)

| # | Route | SDK Method | CLI Command | Mutation | Source | Status |
|---|---|---|---|---|---|---|
| 44 | `/hq/BasicQot` | `client.market.query_basic_qot(...)` | `huasheng quote` | No | Official Docs + SDK v2.3.0 | Covered |
| 45 | `/hq/OrderBook` | `client.market.query_order_book(...)` | `huasheng depth` | No | Official Docs + SDK v2.3.0 | Covered |
| 46 | `/hq/KL` | `client.market.query_kline(...)` | `huasheng kline` | No | Official Docs + SDK v2.3.0 | Covered |
| 47 | `/hq/TimeShare` | `client.market.query_time_share(...)` | `huasheng intraday` | No | Official Docs + SDK v2.3.0 | Covered |
| 48 | `/hq/Ticker` | `client.market.query_ticker(...)` | `huasheng ticks` | No | Official Docs + SDK v2.3.0 | Covered |
| 49 | `/hq/Broker` | `client.market.query_broker(...)` | `huasheng broker` | No | Official Docs + SDK v2.3.0 | Covered |
| 50 | `/hq/UsOptionChainExpireDate` | `client.market.query_us_option_chain_expire_date(...)` | `huasheng options dates` | No | Official Docs + SDK v2.3.0 | Covered |
| 51 | `/hq/UsOptionChainCode` | `client.market.query_us_option_chain_code(...)` | `huasheng options chain` | No | Official Docs + SDK v2.3.0 | Covered |
| 52 | `/hq/UsOverNightTradeCodes` | `client.market.query_us_overnight_trade_codes()` | `huasheng overnight-codes` | No | Official Docs + SDK v2.3.0 | Covered |
| 53 | `/hq/Subscribe` | `client.market.subscribe(...)` | `huasheng quote` (auto-sub) / `stream watch` | No | Official Docs + SDK v2.3.0 | Covered |
| 54 | `/hq/Unsubscribe` | `client.market.unsubscribe(...)` | `huasheng stream watch` (cleanup) | No | Official Docs + SDK v2.3.0 | Covered |

*(All 54 routes are also directly accessible via `huasheng raw <ROUTE> --params-json '...'`.)*

---

## 4. TCP Protobuf Push Coverage (6 / 6 Active + Legacy `0`)

| `NotifyMsgType` | Constant | Protobuf Payload | CLI / SDK Consumer | Source | Status |
|---|---|---|---|---|---|
| `1` | `TradeStockDeliverMsgType` | `TradeStockDeliverNotify` | `TcpPushClient` / `huasheng stream watch --topics trade` | Official PB v2.2.0 + Docs | Covered |
| `2` | `FuturesTradeStockDeliverMsgType` | `TradeStockDeliverNotify` | `TcpPushClient` / `huasheng stream watch --topics trade` | Official PB v2.2.0 + Docs | Covered |
| `20001` | `OrderBookNotifyMsgType` | `OrderBookFullNotify` | `TcpPushClient` / `huasheng stream watch --topics orderbook` | Official PB v2.2.0 + Docs | Covered |
| `20002` | `BrokerQueueNotifyMsgType` | `BrokerNotify` | `TcpPushClient` / `huasheng stream watch --topics broker` | Official PB v2.2.0 + Docs | Covered |
| `20003` | `BasicQotNotifyMsgType` | `BasicQotNotify` | `TcpPushClient` / `huasheng stream watch --topics quote` | Official PB v2.2.0 + Docs | Covered |
| `20004` | `TickerNotifyMsgType` | `TickerNotify` | `TcpPushClient` / `huasheng stream watch --topics ticker` | Official PB v2.2.0 + Docs | Covered |
| `0` | `TrsStockDeliverMsgType` | *(legacy/unsupported)* | Gracefully decoded as raw/ignored event without breaking stream | Official PB v2.2.0 | Covered |

---

## 5. High-Level Convenience Services (`src/huasheng/services/`)

| Service | Key Capabilities |
|---|---|
| `MarketService` (`client.market_service`) | Canonical symbol normalization (`00700.HK`, `AAPL.US`, `600519.SH`, `HSI2506.HK`, `MNQ2506`), batch `/hq/BasicQot`, automatic topic subscription (`auto_subscribe=True`), session-aware `mktTmType` mapping, computed `change` and `change_pct`. |
| `PortfolioService` (`client.portfolio_service`) | Multi-market `portfolio_summary()` pulling funds + holds + FX rates + live quotes to recompute accurate `market_value`, `unrealized_pnl`, and `unrealized_pnl_pct`; auto-paginated `all_open_orders()` and `executions()`. |
| `TradingService` (`client.trading_service`) | Pre-trade `validate_order()` via `order_rules.py` (market × order-type × session matrix, conditional exit-only side/trigger-direction/`validDays` 1–100/`condTrackType` checks, iceberg bounds, halted check, lot-size check, price-deviation check, buying-power / max-sellable check, extended-hours check); signed cross-process `confirm_token` (`preview_order`, `preview_cancel`, `preview_modify`); ergonomic helpers (`buy_limit`, `sell_limit`, `buy_market`, `sell_market`, `place_stop_profit`, `place_stop_loss`, `place_trailing_stop`, `modify_order`, `cancel_order`, `cancel_all_open_orders`, `reconcile_orders`). |
