---
name: huasheng
version: 0.1.0
description: "Query live market data, manage accounts/portfolios, stream real-time quotes/fills, and safely execute HK/US/SH/SZ stock, US option, algo, and futures trades via Huasheng (华盛通 / Valuable Capital) OpenAPI Gateway. TRIGGER on: (1) any Huasheng/华盛通/hstong account, portfolio, cash, margin, or order request; (2) HK/US/CN stock, US option, or futures quotes, order book depth, K-line, ticks, broker queue, or overnight codes (e.g., 700.HK, AAPL.US, BRK.B.US, 600519.SH, 000001.SZ, HSI2506.HK, MNQ2506); (3) placing, modifying, cancelling, or reconciling equity, option, conditional, algo, or futures orders via the `huasheng` CLI."
---

# Huasheng (华盛通) OpenAPI Skill

Production AI-native CLI and workflow guide for Huasheng (华盛通) OpenAPI via `HSOpenAPIGateway` (`huasheng` / `hstong`).

> **Response language**: Match the user's input language (English or Simplified Chinese). If the user input contains only a command, symbol, or lacks a clear language signal, default to **English**.

> **Credential & secret policy**: Never print, log, echo, or commit Trade PINs, RSA private keys, AES keys, or personal phone numbers. Authenticate only via `huasheng auth login --pin-stdin` or `HUASHENG_TRADE_PIN` env var.

---

## Core Rules (Read Before Every Command)

1. **Discover exact flags via `--help`**: Run `huasheng --help` or `huasheng <command> --help` whenever unsure of options. Never guess flags.
2. **Always pass `--format json` in AI calls**: On `--format json`, check `ok == true` (or exit code `0`) for success—**never** check `code == 0` (success envelopes have no top-level `code`). See [`references/output-and-safety.md`](references/output-and-safety.md).
3. **Exit code `10` (`confirmation_required`) is a safety gate, NOT an error**:
   - Every live mutating command (`order buy|sell|place|modify|cancel|batch-cancel|cancel-all`, `algo place|modify|cancel|cancel-sub|action`, `futures place|modify|cancel`, or mutating `raw`) exits `10` unless `--dry-run`, `--yes`, or `--confirm <TOKEN>` is passed.
   - **Workflow**: Run `--dry-run` first to validate and obtain a preview + `confirm_token` → present `action`, `risk`, symbol/side/qty/price, and warnings to the user → **wait for explicit user approval** → re-run with `--confirm <TOKEN>` (or `--yes`).
   - **NEVER** silently append `--yes` or `--confirm` without explicit user confirmation.
4. **Never retry an `AmbiguousOrderError` blindly**: If a live order submission/modification/cancellation times out or drops (`error.type == "ambiguous_order"`), query `huasheng order list` / `huasheng order executions` (or `algo list` / `futures orders`) before resubmitting.
5. **Trade login is required for both trading AND real-time market data**: If any command exits `3` (`not_logged_in` / `1012`), guide the user through [`references/setup-and-auth.md`](references/setup-and-auth.md).

---

## Installing the CLI & Skill

If `huasheng` is missing (`command not found`), confirm with the user and run the local installer bundled in this skill (no remote `curl | sh`):

```bash
# Install both CLI (`uv tool install --force`, fallback `pip install --user`) and AI skill symlinks
bash <this-skill-dir>/scripts/install.sh

# Or CLI only / skill only / dry-run preview
bash <this-skill-dir>/scripts/install.sh --dry-run
bash <this-skill-dir>/scripts/install.sh --cli-only
bash <this-skill-dir>/scripts/install.sh --skill-only --target all
```

Supported `--target` values: `all` (default: `agents`, `gemini`, `claude`), `agents`, `gemini`, `claude`, `custom` (with `--custom-dir <PATH>`).

---

## Symbol Format

Use `<CODE>.<MARKET>` (case-insensitive input, normalized uppercase on output). Never pass a company name or bare ambiguous ticker in trade commands.

| Asset Class | Canonical Input | Wire `stockCode` | Exchange / `dataType` | Examples |
|---|---|---|---|---|
| HK Equity / ETF | `<5-digit>.HK` | `00700.HK` | `K` / `10000` | `700.HK` → `00700.HK`, `1810.HK` → `01810.HK` |
| US Equity | `<TICKER>.US` | `AAPL`, `BRK.B` | `P` / `20000` | `AAPL.US`, `tsla.us`, `BRK.B.US` |
| US Option | `<ROOT><YYMMDD><C\|P><STRIKE>.US` (or bare) | `AAPL220916C3000000` | `P` / `20003` | `AAPL220916C3000000.US`, `AAPL220916C3000000` |
| China Shanghai | `<6-digit>.SH` | `600519.SH` | `t` / `30000` | `600519.SH`, `000001.SH` |
| China Shenzhen | `<6-digit>.SZ` | `000001.SZ` | `v` / `30000` | `000001.SZ`, `300750.SZ` |
| HK Futures | `<ROOT><YYMM\|main>.HK` | `HSI2506.HK`, `HSImain.HK` | `K` / `10010` | `HSI2506.HK`, `HSImain.HK`, `MHI2506.HK` |
| US / Global Futures | `<ROOT><YYMM\|main\|MY>` | `MNQ2506`, `CL2503` | `21000`–`21069` | `MNQ2506`, `MNQmain`, `CL2503`, `GC2506` |

---

## Common Workflows

### 1. Health & Auth Check

```bash
huasheng --format json auth check      # Gateway reachability (HTTP/TCP)
huasheng --format json auth status     # Login session status (never prints PIN/keys)
huasheng --format json config show     # Effective config with secrets redacted
```

### 2. Market Analysis

```bash
huasheng --format json quote 00700.HK AAPL.US 600519.SH
huasheng --format json depth AAPL.US --session regular --book default
huasheng --format json kline AAPL.US --period day --count 30 --adjust qfq
huasheng --format json intraday 00700.HK
huasheng --format json ticks 00700.HK --limit 50
huasheng --format json broker 00700.HK
huasheng --format json options dates AAPL.US
huasheng --format json options chain AAPL.US --expire 2025/06/20 --side call
```

### 3. Account & Portfolio Check

```bash
huasheng --format json portfolio --market all --base HKD   # Live-quote recomputed P&L + FX
huasheng --format json assets --market all
huasheng --format json positions --market all
huasheng --format json order list --market all
huasheng --format json cash-flow --market HK --limit 20
```

### 4. Safe Order Execution (`--dry-run` → User Approval → `--confirm`)

```bash
# Step 1: Preview and validate (lot size, buying power, halted check, price deviation)
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --dry-run

# Step 2: Present preview details & risks to user and obtain EXPLICIT approval.

# Step 3: Execute ONLY after user confirms, using the preview confirm_token (or --yes)
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --confirm <TOKEN>
```

---

## Reference Index (Load On Demand)

Read the relevant reference file **before** executing specialized commands. Do not load all references at once.

| Trigger / Intent | Reference |
|---|---|
| First-time setup, `HSOpenAPIGateway` onboarding, RSA 1024-bit PKCS#8 keys, `config init`, `auth login` / `status` / `check` / `logout`, env vars, or exit code `3` (`1012`) | [`references/setup-and-auth.md`](references/setup-and-auth.md) |
| Interpreting `--format json` envelopes, exit codes (`0`/`1`/`2`/`3`/`10`), handling `exit 10` (`confirmation_required`), `--confirm <TOKEN>`, or `AmbiguousOrderError` reconciliation | [`references/output-and-safety.md`](references/output-and-safety.md) |
| Market data (`quote`, `depth`, `kline`, `intraday`, `ticks`, `broker`, `options`, `overnight-codes`), FX & account (`fx`, `assets`, `positions`, `portfolio`, `cash-flow`, `max-qty`, `margin`, `short-info`, `extended-support`), TCP streaming (`stream watch`), or read-only `raw` | [`references/market-and-account.md`](references/market-and-account.md) |
| Equity/option/conditional orders (`order ...`), algo orders (`algo ...`), futures (`futures ...`), or mutating `raw` calls | [`references/trading-and-algo.md`](references/trading-and-algo.md) |
