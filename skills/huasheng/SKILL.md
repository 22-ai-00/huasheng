---
name: huasheng
version: 0.1.0
description: "Query live market data, manage accounts/portfolios, stream real-time quotes/fills, guide first-time onboarding/authorization, and safely execute HK/US/SH/SZ stock, US option, algo, and futures trades via Huasheng (华盛通 / Valuable Capital) OpenAPI Gateway. TRIGGER on: (1) any request to set up, install, onboard, configure, diagnose, or authorize Huasheng/华盛通/hstong (配置/授权/接入/安装华盛通, huasheng onboard/setup/gateway/doctor/auth); (2) any Huasheng/华盛通/hstong account, portfolio, cash, margin, or order request; (3) HK/US/CN stock, US option, or futures quotes, order book depth, K-line, ticks, broker queue, or overnight codes (e.g., 700.HK, AAPL.US, BRK.B.US, 600519.SH, 000001.SZ, HSI2506.HK, MNQ2506); (4) placing, modifying, cancelling, or reconciling equity, option, conditional, algo, or futures orders via the `huasheng` CLI."
metadata:
  requires:
    bins: ["huasheng"]
---

# Huasheng (华盛通) OpenAPI Skill

Production AI-native CLI and interactive onboarding guide for Huasheng (华盛通) OpenAPI via `HSOpenAPIGateway` (`huasheng` / `hstong`).

> **Response language**: Match the user's input language (English or Simplified Chinese). If the user input contains only a command, symbol, or lacks a clear language signal, default to **English**.

> **Credential & secret policy**: Never ask for, print, log, echo, or commit Trade PINs, RSA private keys, AES keys, `rememberPasswordCache`, or personal phone numbers. Enter phone numbers locally via `huasheng onboard` / `--mobile-prompt`, and authenticate only via terminal `huasheng auth login` / `--pin-stdin` or `HUASHENG_TRADE_PIN`.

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
   - **`need_trade_login`**: Gateway is reachable, session is not logged in → if `data.checks.pin_saved` is `true` and `data.checks.auto_trade_login` is `true`, read-only queries (`quote`, `portfolio`, `positions`, `assets`) will auto-relogin silently (or run `huasheng --format json auth login`); otherwise instruct the user to run `huasheng auth login` (or `huasheng auth save-pin` to store encrypted locally for future silent relogin) in their own local terminal, wait for confirmation, then re-run `huasheng --format json doctor`. **NEVER** ask the user to paste their Trade PIN in chat.
   - **`need_gateway_start`**: Local config or RSA keys already exist, Gateway port is unreachable → if `data.checks.gateway_installed` is `false`, run `huasheng --format json setup gateway-install` automatically first; if `data.checks.password_cached` is `true`, you may run `huasheng --format json gateway start -d` or ask the user to run `huasheng gateway start -d`; otherwise instruct the user to run `huasheng onboard` in their own terminal (enters mobile securely, launches Gateway in `tmux` for one-time SMS device binding, and completes `auth login`), then re-run `huasheng --format json doctor`.
   - **`need_gateway_setup`**: Nothing configured yet → do **one-shot automated prep** first (details in [`references/setup-and-auth.md`](references/setup-and-auth.md)):
     1. Run `huasheng --format json setup bootstrap --trade-source HKG` (in a single call this runs `setup keygen`, auto-detects this machine's public egress IPv4, runs `setup gateway-config` with default international/HK route `HKG` + `rememberPassword=1`, downloads `HSOpenAPIGateway`, and symlinks `config.xml`).
     2. Present the user ONE compact checklist card containing:
        - `data.portal_url` + `data.keys.public_key_pem` (and single-line `public_key_base64`)
        - `data.network.public_egress_ip` for the IP whitelist (remind cloud VM users to assign a static external IP)
        - The single terminal command `huasheng onboard` for them to enter their mobile number locally, complete one-time SMS device binding, and enter their 6-digit Trade PIN (NEVER ask for mobile, password, or PIN in chat).
     3. Once the user confirms, re-run `huasheng --format json doctor` until `data.stage == "ready"`, then fulfill the user's original request.

---

## Core Rules (Read Before Every Command)

1. **Discover exact flags via `--help`**: Run `huasheng --help` or `huasheng <command> --help` whenever unsure of options. Never guess flags.
2. **Always pass `--format json` in AI calls**: On `--format json`, check `ok == true` (or exit code `0`) for success—**never** check `code == 0` (success envelopes have no top-level `code`). See [`references/output-and-safety.md`](references/output-and-safety.md).
3. **Exit code `10` (`confirmation_required`) is a safety gate, NOT an error**:
   - Every live mutating command (`order buy|sell|place|take-profit|stop-loss|trailing-stop|modify|cancel|batch-cancel|cancel-all`, `algo place|modify|cancel|cancel-sub|action`, `futures place|modify|cancel`, or mutating `raw`) exits `10` unless `--dry-run`, `--yes`, or `--confirm <TOKEN>` is passed.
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
# 1. Diagnose, Bootstrap & Gateway Daemon
huasheng --format json doctor                          # Full onboarding & session state machine
huasheng --format json setup bootstrap --trade-source HKG  # One-shot prep: keys + IP + config + Gateway
huasheng --format json gateway status                  # Installed binary, cache, daemon & TradeLogin status
huasheng --format json gateway start -d                # Background start (systemd / tmux / nohup)
huasheng --format json gateway logs -n 50              # Trailing sanitized Gateway logs
huasheng --format json auth check                      # Gateway reachability (HTTP/TCP)
huasheng --format json auth status                     # Login session & saved-PIN status (never prints PIN)
huasheng auth save-pin                                 # Optional: store encrypted PIN locally (user terminal)
huasheng --format json auth clear-pin                  # Remove locally stored encrypted PIN
huasheng --format json config show                     # Effective config with secrets redacted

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
huasheng --format json order types --market all        # Offline order-type & conditional matrix
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --dry-run
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --confirm <TOKEN>
huasheng --format json order stop-loss AAPL.US --qty 10 --trigger 190.00 --market-order --valid-days 7 --dry-run
```

---

## Reference Index (Load On Demand)

Read the relevant reference file **before** executing specialized commands. Do not load all references at once.

| Trigger / Intent | Reference |
|---|---|
| First-time setup, `onboard`, `doctor`, `setup bootstrap`, `setup keygen`, `setup gateway-config`, `setup gateway-install`, `gateway start/stop/status/logs/service-install`, `auth login/status/check/logout`, env vars, or exit code `3` (`1012`) | [`references/setup-and-auth.md`](references/setup-and-auth.md) |
| Interpreting `--format json` envelopes, exit codes (`0`/`1`/`2`/`3`/`10`), handling `exit 10` (`confirmation_required`), `--confirm <TOKEN>`, or `AmbiguousOrderError` reconciliation | [`references/output-and-safety.md`](references/output-and-safety.md) |
| Market data (`quote`, `depth`, `kline`, `intraday`, `ticks`, `broker`, `options`, `overnight-codes`), FX & account (`fx`, `assets`, `positions`, `portfolio`, `cash-flow`, `max-qty`, `margin`, `short-info`, `extended-support`), TCP streaming (`stream watch`), or read-only `raw` | [`references/market-and-account.md`](references/market-and-account.md) |
| Equity/option/conditional orders (`order ...`), algo orders (`algo ...`), futures (`futures ...`), or mutating `raw` calls | [`references/trading-and-algo.md`](references/trading-and-algo.md) |
