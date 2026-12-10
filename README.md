# huasheng — Huasheng (华盛通) OpenAPI SDK, AI-Native CLI & Agent Skill

Production-ready Python SDK, AI-native CLI (`huasheng` / `hstong`), and installable Agent Skill for **Huasheng (华盛通 / Valuable Capital) OpenAPI**.

- **100% Official API Coverage**: Wraps all **54 HTTP endpoints** and **6 active TCP Protobuf push streams** (zero `protoc` required) grounded in [official Huasheng OpenAPI docs](http://quant-open.hstong.com/api-docs/), Official Python SDK v2.3.0, and Official Protobuf v2.2.0. See [`docs/API_COVERAGE.md`](docs/API_COVERAGE.md).
- **High-Level Trading & Portfolio Services**: Canonical `<CODE>.<MARKET>` symbol normalization (HK, US, US Options, SH, SZ, HK/Global Futures), live-quote portfolio P&L recomputation, pre-trade guardrails (halted, lot-size, price-deviation, buying-power checks), and signed cross-process `--confirm` previews.
- **Safety-First AI CLI**: Structured `{ok, data, error, meta}` JSON envelope (`--format json`), mandatory **exit-10 confirmation gate** for all live mutations, and **ADR-0003** strict single-attempt execution on order mutations (`AmbiguousOrderError` reconciliation).
- **100% Offline Testable**: Ships with an in-process HTTP + TCP/Protobuf Mock Gateway test suite that runs completely offline with zero real account credentials.

---

## Architecture

```text
+-----------------------------------+       +--------------------------------------+
|  AI Agent / Terminal / Python App |       |   HSOpenAPIGateway (v2.4.1, Local)   |
|                                   | HTTP  |                                      |
|  - AI Skill (skills/huasheng/)    |------>|  127.0.0.1:11111 (JSON RPC POST)     |---> Huasheng OpenAPI
|  - CLI (huasheng / hstong)        |       |                                      |     openapi.hstong.com
|  - Python SDK (HuashengClient)    |<------|  127.0.0.1:11112 (151B + Protobuf)   |     (RSA-1024 + TLS)
+-----------------------------------+  TCP  +--------------------------------------+
```

---

## Installation

### One-Line AI Skill Install (`npx skills add`, Recommended)

Install the `huasheng` Agent Skill directly into Claude Code, Antigravity/Gemini, Codex, or other compatible agents:

```bash
npx skills add 22-ai-00/huasheng -g -y
```

Then just send your AI Agent one sentence, for example:
- *"帮我配置并授权华盛通账号，然后查询我的持仓和 00700.HK 行情"*
- *"Set up my Huasheng account and check AAPL.US quote"*

The skill guides the Agent to install the `huasheng` CLI standalone (via `scripts/install.sh --cli-only`, falling back to GitHub automatically with no manual `git clone` needed), run `huasheng --format json doctor`, and walk you through RSA-1024 PKCS#8 key generation, Gateway config, and terminal `TradeLogin` step by step.

### Requirements

- Python `>= 3.11`
- [`uv`](https://docs.astral.sh/uv/) (recommended), `pipx`, or `pip`
- Running local [`HSOpenAPIGateway`](http://quant-open.hstong.com/api-docs/quick-start/openapi-sdk-download.html) for live market data and trading

### Local Source Install (CLI + AI Skill Symlinks)

```bash
git clone https://github.com/22-ai-00/huasheng.git
cd huasheng

# Install CLI + AI skill symlinks (agents, gemini, claude)
bash skills/huasheng/scripts/install.sh

# Or preview install actions without modifying the filesystem
bash skills/huasheng/scripts/install.sh --dry-run
```

### Development Install

```bash
uv sync --dev
uv run huasheng --help
```

---

## Gateway & Authentication Setup

1. **Preflight Diagnosis (`doctor`)**:
   ```bash
   huasheng --format json doctor
   ```
   Reports exact readiness `stage`: `need_gateway_setup` → `need_gateway_start` → `need_trade_login` → `ready`.
2. **Huasheng Account, RSA-1024 PKCS#8 Keys & Gateway Config**:
   - Open a Huasheng account via the Huashengtong App and complete the OpenAPI agreement/questionnaire.
   - Generate an unencrypted **RSA 1024-bit PKCS#8** keypair (`0600` private key, `0644` public key) and upload the public key to the Huasheng Developer Portal:
     ```bash
     huasheng --format json setup keygen
     ```
   - Generate `gateway-config.xml` (with `<disableSSLVerify>0</disableSSLVerify>`) and sync CLI `config.toml`:
     ```bash
     huasheng --format json setup gateway-config --country-code CHN --trade-source CHN --env prod
     ```
   - Copy `gateway-config.xml` to your `HSOpenAPIGateway` directory as `config.xml`, fill `<mobile>` if left as `YOUR_MOBILE_NUMBER`, start `HSOpenAPIGateway` (`127.0.0.1:11111` HTTP, `127.0.0.1:11112` TCP), and complete one-time SMS device binding if prompted.
3. **Authenticate (`TradeLogin`) & Re-Check**:

```bash
# Verify Gateway connectivity
huasheng auth check

# Authenticate interactively or via stdin / HUASHENG_TRADE_PIN (never pass plaintext PIN on argv)
huasheng auth login
printf '%s\n' "$HUASHENG_TRADE_PIN" | huasheng auth login --pin-stdin

# Confirm full readiness
huasheng --format json doctor
huasheng auth status
huasheng config show
```

> **Note**: Huasheng OpenAPI requires an active `TradeLogin` session for **both** trading and real-time market data endpoints.

---

## Python SDK Quickstart

```python
from huasheng import HuashengClient

with HuashengClient() as client:
    # Authenticate (encrypted via AES-128-ECB + PKCS7 before sending to Gateway)
    client.session.trade_login("YOUR_TRADE_PIN")  # or read from os.environ["HUASHENG_TRADE_PIN"]

    # High-level market quotes (canonical <CODE>.<MARKET> normalization + auto-subscribe)
    quotes = client.market_service.quotes(["700.HK", "AAPL.US", "600519.SH"])
    for q in quotes:
        print(q.symbol, q.last_price, q.change_pct)

    # Portfolio summary (recomputes P&L from live quotes + FX rates)
    summary = client.portfolio_service.portfolio_summary(base_currency="HKD")
    print(summary.total_equity, summary.total_unrealized_pnl)

    # Dry-run order preview with pre-trade checks & signed confirm_token
    preview = client.trading_service.preview_order(
        symbol="00700.HK",
        side="buy",
        quantity=100,
        price=400.00,
        entrust_type="limit",
    )
    print(preview.confirm_token, preview.warnings)
```

---

## CLI Quickstart

All commands support `--format json` (automatic when non-TTY) and `--format table`.

```bash
# Market Data
huasheng --format json quote 00700.HK AAPL.US 600519.SH
huasheng --format json depth AAPL.US --session regular --book totalview
huasheng --format json kline AAPL.US --period day --count 30 --adjust qfq
huasheng --format json options dates AAPL.US
huasheng --format json options chain AAPL.US --expire 2025/06/20 --side call

# Account & Portfolio
huasheng --format json portfolio --market all --base HKD
huasheng --format json assets --market all
huasheng --format json positions --market all
huasheng --format json order list --market all

# Safe Order Execution (Exit-10 Gate + Signed Confirm Token)
# 1. Preview & validate (exit 0, zero live orders sent)
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --dry-run
# 2. Execute after explicit user confirmation
huasheng --format json order buy 00700.HK --qty 100 --price 400.00 --type limit --confirm <TOKEN>

# Real-time NDJSON Streaming (TCP Protobuf Push)
huasheng --format json stream watch --topics quote,orderbook --symbols 00700.HK AAPL.US --max-events 10 --timeout 30

# Raw Escape Hatch (any of the 54 Gateway routes)
huasheng --format json raw /hs/rate/queryList --params-json '{"rateType":"0"}'
```

---

## AI Skill Package (`skills/huasheng/`)

This repository includes an installable Agent Skill modeled after Longbridge (`SKILL.md` + `references/` + `scripts/install.sh`) and `lark-cli` (`{ok, data, error, meta}` JSON envelope + `exit 10` high-risk approval gate):

```bash
# Install skill symlinks only
bash skills/huasheng/scripts/install.sh --skill-only --target all

# Supported targets: all | agents | gemini | claude | custom
bash skills/huasheng/scripts/install.sh --skill-only --target custom --custom-dir /path/to/skills
```

Skill files:
- [`skills/huasheng/SKILL.md`](skills/huasheng/SKILL.md) — Core skill rules, symbol formats, workflows, and reference index
- [`skills/huasheng/agents/openai.yaml`](skills/huasheng/agents/openai.yaml) — Agent tool metadata
- [`skills/huasheng/references/setup-and-auth.md`](skills/huasheng/references/setup-and-auth.md) — Gateway setup, RSA/AES auth, env vars
- [`skills/huasheng/references/output-and-safety.md`](skills/huasheng/references/output-and-safety.md) — JSON envelope, exit codes (`0`/`1`/`2`/`3`/`10`), `exit 10` confirmation & ADR-0003 reconciliation
- [`skills/huasheng/references/market-and-account.md`](skills/huasheng/references/market-and-account.md) — Market data, FX, account, portfolio, streaming & `raw`
- [`skills/huasheng/references/trading-and-algo.md`](skills/huasheng/references/trading-and-algo.md) — Equity/option/conditional orders, algo orders, futures

---

## Safety & Resilience Design

1. **Exit-10 High-Risk Confirmation Gate**: Any live mutating CLI command invoked without `--dry-run`, `--yes`, or a valid `--confirm <TOKEN>` exits immediately with code `10` (`confirmation_required`) before touching the Gateway.
2. **Signed Cross-Process Confirm Tokens**: `--dry-run` generates an HMAC-SHA256 `confirm_token` (`v1.<expires>.<sig>`, 300s TTL) bound to the exact normalized action, symbol, side, quantity, price, and session.
3. **ADR-0003 Single-Attempt Mutations**: All 12 mutating routes execute at most 1 outbound HTTP attempt; timeouts or drops raise `AmbiguousOrderError` with reconciliation guidance instead of risking duplicate orders.
4. **Pre-Trade Validation**: Blocks suspended symbols, lot-size mismatches, excessive price deviations (`HUASHENG_MAX_PRICE_DEVIATION_PCT`), and insufficient buying power / sellable shares.
5. **Zero-Secret Handling**: Config files are written `0600` (`0700` dir); PINs, private keys, and HMAC secrets are never written to `config.toml` and are masked (`***`) in `config show` and error logs.

---

## Offline Testing & Verification

Run the full lint, typecheck, and Mock-Gateway test suite completely offline with zero credentials:

```bash
uv sync --dev
uv run ruff check src tests
uv run mypy src
uv run pytest -q
```

---

## Documentation

- [Official API Coverage Matrix (`docs/API_COVERAGE.md`)](docs/API_COVERAGE.md)
- [Security Policy (`SECURITY.md`)](SECURITY.md)
- [Contributing Guide (`CONTRIBUTING.md`)](CONTRIBUTING.md)

---

## Disclaimer & License

- **Unofficial Community SDK / Tooling**: This project is an independent open-source wrapper built against Huasheng's public OpenAPI documentation and SDK specifications. It is not affiliated with or endorsed by Huasheng (Valuable Capital / Sina).
- **Trading Risk**: Algorithmic and CLI-driven securities/futures trading carries financial risk. Always verify orders with `--dry-run` and test thoroughly before live execution.
- **License**: [MIT License](LICENSE)
