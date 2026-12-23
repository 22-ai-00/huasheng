# Trading, Conditional Orders, Algo & Futures Reference

> **Mandatory Safety Protocol**: Every live order, modify, cancel, algo, and futures write command triggers **exit code `10` (`confirmation_required`)** unless `--dry-run`, `--yes`, or `--confirm <TOKEN>` is passed. Always run `--dry-run` first, present details to the user, get **explicit approval**, and only then re-run with `--confirm <TOKEN>` (or `--yes`). See [`output-and-safety.md`](output-and-safety.md).

---

## 1. Order & Execution Queries

```bash
# Open / working orders (today)
huasheng --format json order list --market all --limit 20 --cursor 0

# Historical orders
huasheng --format json order history --market HK --start 20250601 --end 20250615 --limit 20

# Today's or historical trade executions (fills)
huasheng --format json order executions --market US --limit 20
huasheng --format json order executions --market HK --start 20250601 --end 20250615

# Active & historical conditional orders
huasheng --format json order cond-list --market US --symbol AAPL.US --page 1 --limit 20
huasheng --format json order cond-history --market US --start "2025-06-01 09:30:00" --end "2025-06-15 16:00:00"
```

---

## 2. Equity & Option Order Execution

### Discover Supported Order Types (`order types`, offline)

```bash
# Inspect full market x order-type matrix without calling Gateway
huasheng --format json order types --market all
huasheng --format json order types --market US --kind conditional
huasheng --format json order types --market HK --kind regular
```

### Standard Buy / Sell (`order buy`, `order sell`)

```bash
# Step 1: Dry-run preview (validates market x type matrix, symbol, halted status, lot size, deviation, buying power)
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type enhanced-limit --dry-run

# Step 2: Execute after user approval using confirm_token from Step 1
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type enhanced-limit --confirm <TOKEN>

# US market sell example (US equity & US options only; HK/SH/SZ do not support type 5 market)
huasheng --format json order sell AAPL.US --qty 10 --type market --session regular --dry-run

# US extended-hours limit order (US equity limit/iceberg-limit/hidden-limit only, not options)
huasheng --format json order buy AAPL.US --qty 10 --price 220.00 --type limit --session extended --dry-run

# US iceberg limit order (0 < --iceberg-size <= --qty)
huasheng --format json order buy AAPL.US --qty 1000 --price 220.00 --type iceberg-limit --iceberg-size 100 --dry-run

# HK odd-lot / dark-pool orders (use --session 0 / regular)
huasheng --format json order sell 00700.HK --qty 50 --price 400.00 --type odd-lot --session regular --dry-run
huasheng --format json order buy 09988.HK --qty 100 --price 85.00 --type dark --session regular --dry-run
```

#### Market × Regular Order Type Matrix (`TradeEntrust`, Day-only — no GTC)

| Code | Alias (Canonical) | ZH Name | HK | US Equity | US Option | SH / SZ | Sessions | Notes |
|---|---|---|---|---|---|---|---|---|
| `0` | `auction-limit` (`alo`) | 竞价限价盘 | ✅ | — | — | — | `0` | Requires positive price |
| `1` | `auction` (`ao`) | 竞价盘 | ✅ | — | — | — | `0` | Java SDK requires positive price |
| `2` | `enhanced-limit` (`enhanced`, `elo`) | 增强限价盘 | ✅ | — | — | — | `0` | HK continuous trading default |
| `3` | `limit` (`lo`) | 限价盘 | ✅ | ✅ | ✅ | ✅ | HK/SH/SZ/Opt: `0`; US Eq: `0`/`1` | Day-only |
| `4` | `special-limit` (`special`, `slo`) | 特别限价盘 | ✅ | — | — | — | `0` | Unfilled cancelled |
| `5` | `market` (`mo`) | 市价盘 | — | ✅ | ✅ | — | `0` | Omit price |
| `6` | `dark` (`dark-pool`, `grey`) | 暗盘 | ✅ | — | — | — | `0` | HK IPO grey market |
| `7` | `odd-lot` (`odd`) | 碎股盘 | ✅ | — | — | — | `0` | Bypasses board lot check |
| `8` | `iceberg-market` | 冰山市价单 | — | ⚠️ | — | — | `0` | Legacy/compat (Java SDK); `1 <= size <= qty` |
| `9` | `iceberg-limit` (`iceberg`) | 冰山限价单 | — | ✅ | — | — | `0`/`1` | Requires `1 <= size <= qty` |
| `10` | `hidden-market` (`hide-market`) | 隐藏市价单 | — | ⚠️ | — | — | `0` | Legacy/compat (Java SDK) |
| `11` | `hidden-limit` (`hidden`) | 隐藏限价单 | — | ✅ | — | — | `0`/`1` | Hidden limit order |

- **No overnight order `sessionType`**: `/hq/UsOverNightTradeCodes` provides overnight market-data quotes only; `/trade/TradeEntrust` only accepts `sessionType` `0`/`1` (regular) and `3`/`5`/`7` (conditional).
- **Order sides (`entrustBs`)**: `buy`=`1` (多头开仓), `sell`=`2` (多头平仓), `short-close`=`3` (空头平仓 / buy-to-cover), `short-open`=`4` (空头开仓 / sell-short). SH/SZ Stock Connect supports `buy` (`1`) and `sell` (`2`) only.
- `--allow-deviation`: bypass default 10% price-deviation guard when intentional.
- `--skip-check`: skip pre-trade quote/buying-power API checks (still enforces static market/type/session/conditional validation and exit-10 gate).

### Conditional Exit Orders (`order take-profit`, `order stop-loss`, `order trailing-stop`)

> **CRITICAL (`2001:业务参数错误` Prevention)**: On Huasheng OpenAPI (`HSOpenAPIGateway` v2.4.1), conditional types `31`–`36` are strictly **exit-only** stop-profit, stop-loss, and trailing-stop orders requiring `--side sell` (`2`, 多头平仓) or `--side short-close` (`3`, 空头平仓), **plus** `--valid-days` (`1`–`100` calendar days). App-side `价格条件单` (`StockCondOrderSet`) and multi-day GTC / dip-buy orders (`--side buy --type 31`) are **NOT exposed** by the Gateway and are rejected upstream with `2001:业务参数错误`.
>
> **`condTrackType` rule**: Only trailing stops (`35`, `36`) accept `--cond-track` with `1`/`pct` (percentage, `0 < value < 100`) or `2`/`spread` (price spread, `0 < value < last_price`). Do **NOT** pass `--cond-track` on `31`–`34`. Value `3` (`FIX_PRICE`) appears only in query responses and is never valid on placement.

#### Conditional Order Matrix (`31`–`36`)

| Code | Alias (Canonical) | ZH Name | Markets | Sessions | Price Mode | `condTrackType` | Trigger vs Last Price (`sell` / `short-close`) |
|---|---|---|---|---|---|---|---|
| `31` | `take-profit-limit` (`tp-limit`) | 止盈限价单 | HK, US Eq | HK: `3`/`5`; US: `3`/`7` | Limit required | Forbidden | `sell`: `> last`; `short-close`: `< last` |
| `32` | `take-profit-market` (`tp-market`) | 止盈市价单 | US Eq | `3` only | Omit (`--market-order`) | Forbidden | `sell`: `> last`; `short-close`: `< last` |
| `33` | `stop-loss-limit` (`stop-limit`) | 止损限价单 | HK, US Eq | HK: `3`/`5`; US: `3`/`7` | Limit required | Forbidden | `sell`: `< last`; `short-close`: `> last` |
| `34` | `stop-loss-market` (`stop-market`) | 止损市价单 | US Eq | `3` only | Omit (`--market-order`) | Forbidden | `sell`: `< last`; `short-close`: `> last` |
| `35` | `trailing-stop-limit` (`tsl-limit`) | 追踪止损限价单 | HK, US Eq | HK: `3`/`5`; US: `3`/`7` | Limit required | Required (`1`/`2`) | `spread < last`; `pct` in `(0, 100)` |
| `36` | `trailing-stop-market` (`tsl-market`) | 追踪止损市价单 | US Eq | `3` only | Omit (`--market-order`) | Required (`1`/`2`) | `spread < last`; `pct` in `(0, 100)` |

- Conditional `sessionType` values: `3`/`regular` (intraday only), `5`/`dark` (HK regular + dark pool), `7`/`extended` (US regular + pre/post, limit `31`/`33`/`35` only). Codes `6`/`8`/`9` are not accepted on `/trade/TradeEntrust`.

```bash
# Take-profit limit sell (type 31, valid 10 calendar days, US regular+pre/post)
huasheng --format json order take-profit AAPL.US \
  --qty 10 --trigger 250.00 --price 249.50 --valid-days 10 --session extended --dry-run

# Stop-loss market sell (type 34, US equity only, session 3 only)
huasheng --format json order stop-loss AAPL.US \
  --qty 10 --trigger 190.00 --market-order --valid-days 7 --dry-run

# Trailing stop limit sell by 5% pullback (type 35)
huasheng --format json order trailing-stop AAPL.US \
  --qty 10 --track-by pct --value 5 --price 195.00 --valid-days 10 --dry-run

# Trailing stop market sell by $3.00 spread (type 36)
huasheng --format json order trailing-stop AAPL.US \
  --qty 10 --track-by spread --value 3.00 --market-order --valid-days 10 --dry-run
```

### Advanced & Raw Orders (`order place`)

Use `order place` for short open/close (`--side short-open`=`4`, `--side short-close`=`3`), explicit raw `--type <CODE>`, or conditional exit orders (`--type 31..36` or aliases, `--session 3|5|7`):

```bash
# Conditional stop-loss limit sell via `order place` (NO --cond-track on 31-34!)
huasheng --format json order place AAPL.US \
  --side sell --qty 10 --price 185.00 --type stop-loss-limit \
  --session regular --cond-value 186.00 --valid-days 7 --dry-run
```

### Modify & Cancel Orders

```bash
# Modify regular order quantity/price
huasheng --format json order modify <ORDER_ID> --symbol 00700.HK --qty 200 --price 398.00 --dry-run

# Modify conditional order (must pass --type matching original 31-36 and --cond-value)
huasheng --format json order modify <COND_ID> --symbol AAPL.US \
  --qty 10 --price 184.00 --type stop-loss-limit --cond-value 185.00 --valid-days 10 --dry-run

# Modify trailing stop order (must also pass --cond-track 1|pct or 2|spread)
huasheng --format json order modify <COND_ID> --symbol AAPL.US \
  --qty 10 --type trailing-stop-market --cond-track pct --cond-value 4 --valid-days 10 --dry-run

# Cancel single regular or conditional order (--type is required for conditional 31-36!)
huasheng --format json order cancel <ORDER_ID> --symbol 00700.HK --dry-run
huasheng --format json order cancel <COND_ID> --symbol AAPL.US --type stop-loss-limit --dry-run

# Batch cancel regular orders in one market (does NOT cancel conditional orders 31-36)
huasheng --format json order batch-cancel --market HK --order-ids ID1,ID2 --dry-run

# Cancel all open regular orders (does NOT cancel conditional orders 31-36)
huasheng --format json order cancel-all --market all --dry-run
huasheng --format json order cancel-all --market US --symbol AAPL.US --dry-run
```

---

## 3. Algo Orders (`algo`)

```bash
# Query algo parent orders & child entrust IDs
huasheng --format json algo list --start 20250601 --end 20250615 --market HK --page 1 --limit 30
huasheng --format json algo sub-orders <ORDER_ID> --date 20250615 --market HK

# Place an algo order (strategy: vwap|twap|iceberg|tpov|inline; sensitivity: neutral|aggressive|passive)
huasheng --format json algo place 00700.HK \
  --side buy --qty 1000 --price 400.00 \
  --strategy twap --entrust-type limit --session 0 \
  --max-volume 200 --sensitivity neutral \
  --start-time 093000 --end-time 153000 --interval 60 --dry-run

# Modify an algo order
huasheng --format json algo modify <ORDER_ID> --symbol 00700.HK --qty 1200 --price 402.00 --dry-run

# Control / cancel algo parent or child order
huasheng --format json algo action <ORDER_ID> --market HK --action suspend --dry-run   # start|stop|suspend|resume
huasheng --format json algo cancel <ORDER_ID> --market HK --dry-run
huasheng --format json algo cancel-sub <ORDER_ID> --sub-order-id <SUB_ID> --market HK --dry-run
```

---

## 4. Futures Trading (`futures`)

```bash
# Contract info, funds, positions, max buy/sell qty
huasheng --format json futures info HSI2506.HK MNQ2506
huasheng --format json futures funds
huasheng --format json futures positions
huasheng --format json futures max-qty HSI2506.HK

# Futures orders & executions
huasheng --format json futures orders
huasheng --format json futures history-orders --start 20250601 --end 20250615 --page 1 --limit 20
huasheng --format json futures executions
huasheng --format json futures history-executions --start 20250601 --end 20250615 --page 1 --limit 20

# Place / modify / cancel futures order (always --dry-run first!)
huasheng --format json futures place HSI2506.HK --side buy --qty 1 --price 23500 --type limit --valid-type 0 --dry-run
huasheng --format json futures modify <ORDER_ID> --contract HSI2506.HK --side buy --qty 2 --price 23450 --dry-run
huasheng --format json futures cancel <ORDER_ID> --contract HSI2506.HK --dry-run
```

---

## 5. Raw Escape Hatch (Mutating Routes)

Mutating routes via `raw` enforce the same exit-10 confirmation gate and ADR-0003 single-attempt policy:

```bash
huasheng --format json raw /trade/TradeCancelEntrust --params-json '{"exchangeType":"K","entrustId":"12345","stockCode":"00700.HK"}' --dry-run
```
