# Setup, Gateway Onboarding & Authentication

Huasheng (华盛通) OpenAPI uses a **local/self-hosted Gateway architecture** (`HSOpenAPIGateway` v2.4.1). The `huasheng` CLI connects over loopback (`127.0.0.1:11111` HTTP, `127.0.0.1:11112` TCP) to your running `HSOpenAPIGateway` process, which holds your upstream TLS/RSA session.

**Official Documentation:** <http://quant-open.hstong.com/api-docs/>

---

## 1. Prerequisites (Huasheng Account & Gateway)

1. **Open Account & Sign API Agreement**: Open a Huasheng securities/futures account in the Huashengtong App and complete the OpenAPI application/questionnaire (review typically takes 2–3 business days).
2. **Generate RSA 1024-bit PKCS#8 Keypair** (unencrypted private key required by Gateway):
   ```bash
   openssl genrsa -out rsa_private_raw.pem 1024
   openssl pkcs8 -topk8 -inform PEM -in rsa_private_raw.pem -outform PEM -nocrypt -out rsa_private_pkcs8.pem
   openssl rsa -in rsa_private_raw.pem -pubout -out rsa_public.pem
   ```
   Upload `rsa_public.pem` in the Huasheng Developer Portal and note the platform public key (`platPubKeyPath`).
3. **Configure & Start `HSOpenAPIGateway` (v2.4.1)**:
   - Configure `config.xml` (`domain`: `https://openapi.hstong.com` for prod or `https://openapi-daily.hstong.com` for test; `privateKeyPath`, `platPubKeyPath`, `mobile`, `countryCode`, `tradeSource`: `CHN`/`HKG`, `listenIp`: `127.0.0.1`, `listenHttpPort`: `11111`, `listenTcpPort`: `11112`).
   - Complete one-time device binding via official `HsOpenAPIDeviceBind` or Gateway's first-run SMS verification flow.
   - Keep `HSOpenAPIGateway` running locally while using `huasheng`.

> **Account scope**: One Huasheng developer account maps 1:1 to one Huasheng ID and its underlying securities/futures account.

---

## 2. Configure the `huasheng` CLI

```bash
# Check config file location (default: ${XDG_CONFIG_HOME:-~/.config}/huasheng/config.toml)
huasheng --format json config path

# Initialize local config (created with 0700 dir / 0600 file permissions)
huasheng --format json config init --host 127.0.0.1 --http-port 11111 --tcp-port 11112 --env prod

# Update individual settings
huasheng --format json config set timeout 15.0

# Inspect effective configuration (sensitive fields are always masked as ***)
huasheng --format json config show
```

### Environment Variables & Precedence

Precedence order: **CLI flags > environment variables > `config.toml` > defaults**.

| Variable | Default | Description |
|---|---|---|
| `HUASHENG_CONFIG_FILE` | `${XDG_CONFIG_HOME:-~/.config}/huasheng/config.toml` | Custom config TOML path |
| `HUASHENG_HOST` | `127.0.0.1` | Gateway host |
| `HUASHENG_HTTP_PORT` | `11111` | Gateway HTTP RPC port |
| `HUASHENG_TCP_PORT` | `11112` | Gateway TCP Protobuf push port |
| `HUASHENG_ENV` | `prod` | Environment (`prod` or `test`) |
| `HUASHENG_TIMEOUT` | `10.0` | HTTP request timeout in seconds |
| `HUASHENG_TRADE_PIN` | *(unset)* | Runtime 6-digit trade PIN (never written to disk) |
| `HUASHENG_TRADE_AES_KEY` | `m+qS04/2CH1OweCnmXZ3TDZkCQS+hBzY` | Base64 AES-128-ECB key for `TradeLogin` |
| `HUASHENG_VERIFY_PUSH_SIG` | `false` | Verify `SHA1WithRSA` signature on TCP push frames |
| `HUASHENG_PLATFORM_PUBLIC_KEY` | *(unset)* | Optional SPKI Base64/PEM override for push verification |
| `HUASHENG_AUTO_SUBSCRIBE` | `true` | Auto-subscribe on high-level market queries |
| `HUASHENG_MAX_PRICE_DEVIATION_PCT` | `10.0` | Default max limit-price deviation guard (%) |

---

## 3. Authenticate (`TradeLogin`)

**Mandatory gate**: Both trading endpoints AND real-time market data endpoints require an active `TradeLogin` session.

```bash
# 1. Verify Gateway connectivity
huasheng --format json auth check

# 2. Check current login status
huasheng --format json auth status

# 3. Log in securely (recommended: stdin or HUASHENG_TRADE_PIN env var, or interactive prompt)
printf '%s\n' "$HUASHENG_TRADE_PIN" | huasheng --format json auth login --pin-stdin

# 4. Log out when finished
huasheng --format json auth logout
```

### Security Rules (Non-Negotiable)

- **Never** pass a trade PIN as a plaintext CLI flag or write it into `config.toml`, scripts, logs, or chat responses.
- **Never** read, print, or commit `rsa_private_pkcs8.pem`, `.env`, or `confirm_hmac.key`.
- Trade session lifetime follows your Huasheng App security setting; re-run `auth login` after Gateway restart or disconnect (`exit 3`, code `1012`).
