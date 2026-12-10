# Market Data, Account, Portfolio & Streaming Reference

All commands support global `--format json|table`, `--host`, `--port`, `--tcp-port`, `--timeout`, `--config`, `--verbose`. Always pass `--format json` in AI calls.

---

## 1. Market Data Commands

### Real-Time Quotes & Order Book

```bash
# Batch real-time quotes (auto-subscribes by default; pass --no-auto-sub to skip subscribe)
huasheng --format json quote 00700.HK AAPL.US 600519.SH
huasheng --format json quote AAPL.US --session pre        # regular | pre | post | overnight | hk
huasheng --format json quote 00700.HK --delay             # delayed quote flag

# Order book depth (10-level HK/US or Arca/TotalView)
huasheng --format json depth 00700.HK --session hk --book default
huasheng --format json depth AAPL.US --session regular --book totalview   # default | totalview | arca

# HK broker queue (HK symbols only)
huasheng --format json broker 00700.HK
```

### K-Line, Intraday & Ticks

```bash
# Candlestick bars (max 1500 bars per request)
# --period: 1m|3m|5m|15m|30m|60m|120m|day|5d|week|month|quarter|year
# --adjust: qfq|hfq|none   --direction: left|right
huasheng --format json kline AAPL.US --period day --count 30 --adjust qfq
huasheng --format json kline 00700.HK --period 5m --start 20250601 --count 100 --direction left

# Intraday time-share curve
huasheng --format json intraday AAPL.US --session regular

# Recent trades / ticks (max 1000)
huasheng --format json ticks 00700.HK --limit 50 --session hk
```

### US Options & Overnight Codes

```bash
# List US option expiration dates
huasheng --format json options dates AAPL.US

# Query US option chain for a given expiration date (YYYY/MM/DD)
huasheng --format json options chain AAPL.US --expire 2025/06/20
huasheng --format json options chain AAPL.US --expire 2025/06/20 --moneyness in --side call

# List US symbols supporting overnight trading
huasheng --format json overnight-codes
```

> **Note**: `/hq/Subscribe` allows up to 200 concurrent symbols. High-level `quote` handles subscription automatically unless `--no-auto-sub` is set.

---

## 2. FX, Account, Portfolio & Pre-Trade Queries

### FX & Portfolio Summary

```bash
# FX rates (--type exchange|immediate)
huasheng --format json fx --type exchange

# Unified portfolio summary (recomputes position market value & P&L from live quotes + FX)
huasheng --format json portfolio --market all --base HKD     # --market HK|US|SH|SZ|all, --base HKD|USD|CNY

# Raw margin & fund info (buying power, cash, margin ratio, maintenance call)
huasheng --format json assets --market all
huasheng --format json assets --market US

# Raw holdings list
huasheng --format json positions --market all
```

> **Important**: Huasheng's upstream `TradeQueryHoldsList` and `TradeQueryMarginFundInfo` document `marketValue` / `incomeBalance` / `lastPrice` as unreliable. Prefer `huasheng portfolio`, which recomputes P&L from live `/hq/BasicQot` quotes + `costPrice` + `currentAmount`.

### Cash Flow & Pre-Trade Eligibility

```bash
# Today's cash flow (omit --start/--end) or historical cash flow (with --start & --end)
huasheng --format json cash-flow --market HK --limit 20 --cursor 0
huasheng --format json cash-flow --market US --start 20250601 --end 20250615 --limit 20

# Maximum buy/sell quantity at a target price
huasheng --format json max-qty 00700.HK --price 400.00 --type limit

# Margin ratio & full margin details
huasheng --format json margin AAPL.US

# Short-selling availability & borrow info
huasheng --format json short-info AAPL.US

# Pre/post/overnight trading eligibility for a symbol
huasheng --format json extended-support AAPL.US
```

---

## 3. Real-Time TCP Protobuf Streaming (`stream watch`)

`stream watch` connects to the Gateway TCP push port (`11112`), subscribes to requested market topics, and emits **one JSON event per line (NDJSON)** to `stdout`:

```bash
# Stream quotes & order book for 10 events or 30 seconds
huasheng --format json stream watch --topics quote,orderbook --symbols 00700.HK AAPL.US --max-events 10 --timeout 30

# Stream trade execution notifications with a stderr readiness marker (for background agents)
huasheng --format json stream watch --topics trade,quote --symbols AAPL.US --ready-marker --timeout 60

# Keep existing subscriptions active on exit
huasheng --format json stream watch --topics ticker --symbols 00700.HK --max-events 20 --no-unsubscribe
```

- Supported `--topics`: `quote`, `orderbook`, `broker`, `ticker`, `trade` (comma-separated).
- `--ready-marker` writes `{"ready": true}` to `stderr` once connected and subscribed.
- `--max-events` / `--timeout` ensure bounded, clean exit (`exit 0`) with automatic unsubscribe unless `--no-unsubscribe` is set.

---

## 4. Raw Escape Hatch (Read-Only Queries)

For direct inspection of any of the 54 Gateway HTTP routes:

```bash
huasheng --format json raw /hs/rate/queryList --params-json '{"rateType":"0"}'
huasheng --format json raw /hq/UsOverNightTradeCodes --params-json '{}'
```

> Mutating routes invoked via `raw` automatically trigger the `exit 10` high-risk confirmation gate.
