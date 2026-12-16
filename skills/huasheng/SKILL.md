---
name: huasheng
version: 0.1.0
description: "Query live market data, manage accounts/portfolios, stream real-time quotes/fills, guide first-time onboarding/authorization, and safely execute HK/US/SH/SZ stock, US option, algo, and futures trades via Huasheng (华盛通 / Valuable Capital) OpenAPI Gateway. TRIGGER on: (1) any request to set up, install, onboard, configure, diagnose, or authorize Huasheng/华盛通/hstong (配置/授权/接入/安装华盛通, huasheng setup/doctor/auth); (2) any Huasheng/华盛通/hstong account, portfolio, cash, margin, or order request; (3) HK/US/CN stock, US option, or futures quotes, order book depth, K-line, ticks, broker queue, or overnight codes (e.g., 700.HK, AAPL.US, BRK.B.US, 600519.SH, 000001.SZ, HSI2506.HK, MNQ2506); (4) placing, modifying, cancelling, or reconciling equity, option, conditional, algo, or futures orders via the `huasheng` CLI."
metadata:
  requires:
    bins: ["huasheng"]
---

# Huasheng (华盛通) OpenAPI Skill

Production AI-native CLI and interactive onboarding guide for Huasheng (华盛通) OpenAPI via `HSOpenAPIGateway` (`huasheng` / `hstong`).

> **Response language**: Match the user's input language (English or Simplified Chinese). If the user input contains only a command, symbol, or lacks a clear language signal, default to **English**.

> **Credential & secret policy**: Never ask for, print, log, echo, or commit Trade PINs, RSA private keys, AES keys, or personal phone numbers. Authenticate only via terminal `huasheng auth login` / `--pin-stdin` or `HUASHENG_TRADE_PIN`.

---

## First-Run & One-Sentence Guided Authorization (`doctor`)

Even when a user only sends one sentence (e.g. "帮我查下华盛通持仓，顺便引导我完成授权" or "Set up Huasheng and check AAPL.US"), **run preflight first**:

1. **Ensure the `huasheng` CLI is installed**:
   Check `command -v huasheng`. If missing, confirm with the user and run the standalone installer bundled in this skill (works directly after `npx skills add 22-ai-00/huasheng` with **no git clone required**):
   ```bash
   bash <this-skill-dir>/scripts/install.sh --cli-only
   ```
2. **Diagnose current readiness (`doctor`)**:
   ```bash
   huasheng --format json doctor
   ```
3. **Follow `data.stage` step by step (never skip ahead)**:
   - **`ready`**: Gateway is reachable and `TradeLogin` is active → execute the user's original query/trade request immediately.
   - **`need_trade_login`**: Gateway is reachable, session is not logged in → instruct the user to run `huasheng auth login` in their own local terminal (or set `HUASHENG_TRADE_PIN`), wait for confirmation, then re-run `huasheng --format json doctor`. **NEVER** ask the user to paste their Trade PIN in chat.
   - **`need_gateway_start`**: Local config or RSA keys already exist, Gateway port is unreachable → if `data.checks.gateway_installed` is `false`, run `huasheng --format json setup gateway-install` automatically first; then instruct the user to fill their mobile number via `huasheng setup gateway-config --force --mobile-prompt` (if placeholder) and start Gateway via `huasheng setup gateway-start` in their own terminal (ideally inside `tmux`/`screen`, or update host/ports via `huasheng config init` if running elsewhere), then re-run `huasheng --format json doctor`.
   - **`need_gateway_setup`**: Nothing configured yet → walk the user interactively **one step at a time** (details in [`references/setup-and-auth.md`](references/setup-and-auth.md)):
     1. Confirm Huasheng account & OpenAPI permission approval (`data.official_links.guidelines`).
     2. Run `huasheng --format json setup keygen`, share `public_key_path` / `public_key_pem` and `portal_url`, and ask the user to upload the public key and add this machine's **public egress IP** to the IP whitelist in the Developer Portal (recommend binding a static external IP on cloud VMs).
     3. Run `huasheng --format json setup gateway-config` (use `--trade-source HKG` for international/Hong Kong trade routing, or `CHN` for mainland; `--country-code` is the login mobile phone region) to generate `gateway-config.xml` + sync `config.toml`, then run `huasheng --format json setup gateway-install` to automatically download `HSOpenAPIGateway` and link `config.xml`.
     4. Have the user enter their login mobile locally via `huasheng setup gateway-config --force --country-code <CC> --trade-source <TS> --mobile-prompt` (NEVER ask for mobile or PIN in chat), launch `huasheng setup gateway-start` in their own terminal (ideally inside `tmux`/`screen`) to complete one-time SMS device binding, and run `huasheng auth login` in terminal.
     5. Re-run `huasheng --format json doctor` until `data.stage == "ready"`, then fulfill the user's original request.

---

## Core Rules (Read Before Every Command)

1. **Discover exact flags via `--help`**: Run `huasheng --help` or `huasheng <command> --help` whenever unsure of options. Never guess flags.
2. **Always pass `--format json` in AI calls**: On `--format json`, check `ok == true` (or exit code `0`) for success—**never** check `code == 0` (success envelopes have no top-level `code`). See [`references/output-and-safety.md`](references/output-and-safety.md).
3. **Exit code `10` (`confirmation_required`) is a safety gate, NOT an error**:
   - Every live mutating command (`order buy|sell|place|modify|cancel|batch-cancel|cancel-all`, `algo place|modify|cancel|cancel-sub|action`, `futures place|modify|cancel`, or mutating `raw`) exits `10` unless `--dry-run`, `--yes`, or `--confirm <TOKEN>` is passed.
   - **Workflow**: Run `--dry-run` first to validate and obtain a preview + `confirm_token` → present `action`, `risk`, symbol/side/qty/price, and warnings to the user → **wait for explicit user approval** → re-run with `--confirm <TOKEN>` (or `--yes`).
   - **NEVER** silently append `--yes` or `--confirm` without explicit user confirmation.
4. **Never retry an `AmbiguousOrderError` blindly**: If a live order submission/modification/cancellation times out or drops (`error.type == "ambiguous_order"`), query `huasheng order list` / `huasheng order executions` (or `algo list` / `futures orders`) before resubmitting.
5. **Trade login is required for both trading AND real-time market data**: If any command exits `3` (`not_logged_in` / `1012`), run `huasheng --format json doctor` and follow [`references/setup-and-auth.md`](references/setup-and-auth.md).

---

## Installing / Reinstalling via `install.sh`

```bash
# Install `huasheng` CLI standalone (works inside `npx skills add` directory)
bash <this-skill-dir>/scripts/install.sh --cli-only
bash <this-skill-dir>/scripts/install.sh --cli-only --with-gateway

# Preview actions or override package source
bash <this-skill-dir>/scripts/install.sh --dry-run
bash <this-skill-dir>/scripts/install.sh --cli-only --source /path/to/huasheng

# Install skill symlinks from a cloned repo (all | agents | gemini | claude | custom)
bash <this-skill-dir>/scripts/install.sh --skill-only --target all
```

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

```bash
# 1. Diagnose & Auth
huasheng --format json doctor          # Full onboarding & session state machine
huasheng --format json auth check      # Gateway reachability (HTTP/TCP)
huasheng --format json auth status     # Login session status (never prints PIN/keys)
huasheng --format json config show     # Effective config with secrets redacted

# 2. Market Analysis
huasheng --format json quote 00700.HK AAPL.US 600519.SH
huasheng --format json depth AAPL.US --session regular --book default
huasheng --format json kline AAPL.US --period day --count 30 --adjust qfq
huasheng --format json options dates AAPL.US
huasheng --format json options chain AAPL.US --expire 2025/06/20 --side call

# 3. Account & Portfolio
huasheng --format json portfolio --market all --base HKD
huasheng --format json assets --market all
huasheng --format json positions --market all
huasheng --format json order list --market all

# 4. Safe Order Execution (--dry-run -> Explicit User Approval -> --confirm)
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --dry-run
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --confirm <TOKEN>
```

---

## Reference Index (Load On Demand)

Read the relevant reference file **before** executing specialized commands. Do not load all references at once.

| Trigger / Intent | Reference |
|---|---|
| First-time setup, `doctor`, `setup keygen`, `setup gateway-config`, `setup gateway-install`, `setup gateway-start`, `HSOpenAPIGateway` onboarding, `auth login/status/check/logout`, env vars, or exit code `3` (`1012`) | [`references/setup-and-auth.md`](references/setup-and-auth.md) |
| Interpreting `--format json` envelopes, exit codes (`0`/`1`/`2`/`3`/`10`), handling `exit 10` (`confirmation_required`), `--confirm <TOKEN>`, or `AmbiguousOrderError` reconciliation | [`references/output-and-safety.md`](references/output-and-safety.md) |
| Market data (`quote`, `depth`, `kline`, `intraday`, `ticks`, `broker`, `options`, `overnight-codes`), FX & account (`fx`, `assets`, `positions`, `portfolio`, `cash-flow`, `max-qty`, `margin`, `short-info`, `extended-support`), TCP streaming (`stream watch`), or read-only `raw` | [`references/market-and-account.md`](references/market-and-account.md) |
| Equity/option/conditional orders (`order ...`), algo orders (`algo ...`), futures (`futures ...`), or mutating `raw` calls | [`references/trading-and-algo.md`](references/trading-and-algo.md) |
