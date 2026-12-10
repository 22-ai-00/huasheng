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

### Standard Buy / Sell (`order buy`, `order sell`)

```bash
# Step 1: Dry-run preview (validates symbol, halted status, lot size, price deviation, buying power)
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --dry-run

# Step 2: Execute after user approval using confirm_token from Step 1
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --confirm <TOKEN>

# Market sell example (preview first!)
huasheng --format json order sell AAPL.US --qty 10 --type market --session 0 --dry-run

# Iceberg order example
huasheng --format json order buy 00700.HK --qty 1000 --price 400.00 --type iceberg --iceberg-size 100 --dry-run
```

- `--type` options for `order buy|sell`: `limit`, `market`, `enhanced`, `auction`, `auction-limit`, `special`, `dark`, `odd`, `iceberg`, `hidden`.
- `--session`: `0` (regular), `1` (extended/pre-post/overnight as supported).
- `--allow-deviation`: bypass default 10% price-deviation guard when intentional.
- `--skip-check`: skip pre-trade quote/buying-power API checks (still enforces symbol/qty validation and exit-10 gate).

### Advanced & Conditional Orders (`order place`)

Use `order place` for short open/close (`--side short-open|short-close`), explicit raw `--type <CODE>`, or conditional orders (`--type 31..36`, `--session 3|5|7`):

```bash
# Conditional stop-loss / take-profit / trailing stop order preview
huasheng --format json order place AAPL.US \
  --side sell --qty 10 --price 185.00 --type 33 \
  --session 3 --cond-track 1 --cond-value 186.00 --valid-days 7 --dry-run
```

### Modify & Cancel Orders

```bash
# Modify order quantity/price
huasheng --format json order modify <ORDER_ID> --symbol 00700.HK --qty 200 --price 398.00 --dry-run

# Cancel single order
huasheng --format json order cancel <ORDER_ID> --symbol 00700.HK --dry-run

# Batch cancel specific orders in one market
huasheng --format json order batch-cancel --market HK --order-ids ID1,ID2 --dry-run

# Cancel all open orders (optionally filtered by market and/or symbol)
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
