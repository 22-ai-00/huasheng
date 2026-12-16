# Setup, Gateway Onboarding & Authentication

Huasheng (华盛通) OpenAPI uses a **local/self-hosted Gateway architecture** (`HSOpenAPIGateway` v2.4.1). The `huasheng` CLI connects over loopback (`127.0.0.1:11111` HTTP, `127.0.0.1:11112` TCP) to your running `HSOpenAPIGateway` process, which holds your upstream TLS/RSA session.

- **Official Documentation:** <http://quant-open.hstong.com/api-docs/>
- **Onboarding Guidelines:** <http://quant-open.hstong.com/api-docs/introduction/guidelines.html>
- **Developer Portal (Apply & Upload Public Key):** <https://passport.hstong.com/login?target=https%253A%252F%252Fquant-open.hstong.com%252Fdeveloper%252Fapply>
- **Gateway & SDK Downloads (v2.4.1):** <http://quant-open.hstong.com/api-docs/quick-start/openapi-sdk-download.html>

---

## 1. Interactive Agent Onboarding State Machine (`huasheng doctor`)

Always start onboarding or troubleshooting with the read-only diagnostic command:

```bash
huasheng --format json doctor
```

Inspect `data.stage` and follow the corresponding branch **one step at a time**:

| `data.stage` | Meaning | Agent Action |
|---|---|---|
| `ready` | Gateway reachable + `TradeLogin` active | Proceed immediately to the user's requested query or trade workflow. |
| `need_trade_login` | Gateway reachable, session not logged in | Tell the user to run `huasheng auth login` in their terminal (or export `HUASHENG_TRADE_PIN`), then re-run `doctor`. **NEVER** ask for Trade PIN in chat. |
| `need_gateway_start` | Config/keys exist locally, Gateway HTTP port unreachable | If `checks.gateway_installed` is `false`, run `huasheng --format json setup gateway-install` first; if `checks.password_cached` is `true`, start with `huasheng gateway start -d`; otherwise ask the user to run `huasheng onboard` in their own terminal, then re-run `doctor`. |
| `need_gateway_setup` | No config, keys, or reachable Gateway found | Run `huasheng --format json setup bootstrap --trade-source HKG` in one call, send the user their public key + detected public egress IP + `huasheng onboard`, then verify with `doctor`. |

---

## 2. One-Shot AI Bootstrap & Foolproof Terminal Wizard

### Recommended AI Flow (`setup bootstrap` -> `onboard`)
```bash
# Single non-interactive idempotent call: keygen + public IPv4 + gateway-config (HKG, rememberPassword=1) + gateway-install
huasheng --format json setup bootstrap --trade-source HKG
```
- Returns `keys.public_key_pem`, `keys.public_key_base64`, `network.public_egress_ip`, `portal_url`, and `human_actions`.
- Then instruct the user to:
  1. Upload the public key and add `network.public_egress_ip` to the IP whitelist in the Huasheng Developer Portal (assign a static external IP on cloud VMs).
  2. Run `huasheng onboard` in their own terminal to enter their mobile number securely, complete one-time SMS device binding (in `tmux` automatically if available), and enter their 6-digit Trade PIN.

### Managed Gateway Lifecycle (`huasheng gateway ...`)
```bash
huasheng --format json gateway status           # Installed binary, password_cached, daemon & TradeLogin status
huasheng --format json gateway start -d         # Background start (systemd / tmux / nohup; auto-login after first bind)
huasheng --format json gateway logs -n 50       # Trailing sanitized INFO/WARNING/ERROR gateway logs
huasheng --format json gateway stop             # Gracefully stop managed background gateway
huasheng --format json gateway service-install  # Linux user-level systemd service (no sudo required)
```

---

## 2b. Granular Step-by-Step Setup Commands (Manual Reference)

### Step A — Confirm Account & OpenAPI Approval
- Ask the user whether they have already opened a Huasheng account in the Huashengtong App and submitted/approved the OpenAPI developer agreement & questionnaire at `data.official_links.guidelines` (compliance review typically takes 2–3 business days).
- Note: One Huasheng developer account maps 1:1 to one Huasheng ID and its underlying securities/futures account.

### Step B — Generate RSA-1024 PKCS#8 Keypair (`setup keygen`)
Run:
```bash
huasheng --format json setup keygen
```
- Creates `${XDG_CONFIG_HOME:-~/.config}/huasheng/keys/rsa_private_pkcs8.pem` (`0600`, unencrypted PKCS#8) and `rsa_public.pem` (`0644`, SPKI).
- Never print or read `rsa_private_pkcs8.pem`. Share only `public_key_path`, `public_key_pem` / `public_key_base64`, and `portal_url` with the user so they can upload the public key in the Huasheng Developer Portal.
- Also remind the user to add the **public egress IP** of the machine running `HSOpenAPIGateway` to the Developer Portal IP whitelist (on cloud VMs, assign a **static external IP** so reboots do not invalidate the whitelist).
- Add `--force` only if regenerating keys not yet bound on the Developer Portal.

### Step C — Generate `gateway-config.xml` & Sync CLI `config.toml` (`setup gateway-config`)
```bash
# Generates ${XDG_CONFIG_HOME:-~/.config}/huasheng/gateway-config.xml (0600)
# with mobile placeholder YOUR_MOBILE_NUMBER unless --mobile / --mobile-stdin / --mobile-prompt is provided,
# and syncs host/ports/env into config.toml by default.
huasheng --format json setup gateway-config \
  --country-code CHN \
  --trade-source HKG \
  --env prod
```
- Never ask the user to paste sensitive phone numbers in chat; leave `--mobile` unset when invoked by an AI agent so the user enters it locally via `--mobile-prompt`.
- `--country-code` is the login mobile phone region (e.g. `CHN` for `+86`, `HKG` for `+852`); `--trade-source` defaults to `HKG` (international/Hong Kong route; pass `CHN` for mainland route); `--remember-password` defaults to enabled (`<rememberPassword>1</rememberPassword>`) so subsequent restarts after first SMS device binding auto-login; `--env` supports `prod` (`https://openapi.hstong.com`) or `test` (`https://openapi-daily.hstong.com`).
- Re-running with `--force` without any mobile flag preserves a previously configured real `<mobile>` value and existing `<rememberPasswordCache>` (unless `--no-remember-password` is passed).
- Generated XML keeps `<disableSSLVerify>0</disableSSLVerify>` (TLS verification enabled) and auto-points `<privateKeyPath>` to `rsa_private_pkcs8.pem`.

### Step D — Auto-Download & Install `HSOpenAPIGateway` (`setup gateway-install`)
```bash
huasheng --format json setup gateway-install
```
- Automatically downloads the official `HSOpenAPIGateway` package for `sys.platform` into `${XDG_CONFIG_HOME:-~/.config}/huasheng/gateway/`:
  - **Linux (`linux`)**: extracts `HSOpenAPIGateway` from the official `.tar.gz`, marks it `0755`, and symlinks `config.xml` → `../gateway-config.xml`.
  - **Windows (`win32`)**: extracts `HSOpenAPIGateway.exe` from the official `.zip` and copies `gateway-config.xml` to `config.xml` (`0600`).
  - **macOS (`darwin`)**: downloads the official GUI `.dmg` (`manual_install_required: true`); open it to install the GUI app and import `rsa_private_pkcs8.pem` and settings.
- Supports `--archive <path>` for offline/pre-downloaded archives, `--dir <path>` for custom directories, and `--force` to re-download.

### Step E — Enter Mobile Locally & Start `HSOpenAPIGateway` (`huasheng onboard` / `gateway start`)
For everyday use, prefer the guided `huasheng onboard` wizard or `huasheng gateway start [-d]`. For manual step-by-step control in your own terminal (ideally inside `tmux new -s hsgw` or `screen` so Gateway stays running):
```bash
# 1. Enter login mobile number with hidden input (adjust --country-code / --trade-source as needed)
huasheng setup gateway-config --force --country-code CHN --trade-source HKG --mobile-prompt

# 2. Launch HSOpenAPIGateway interactively and complete one-time SMS device binding
huasheng setup gateway-start
```
- `setup gateway-start` verifies that the binary and `config.xml` exist and refuses to launch if `<mobile>` is still `YOUR_MOBILE_NUMBER`.
- For macOS GUI: open the installed `HSOpenAPIGateway` app, import `rsa_private_pkcs8.pem` and login credentials in GUI settings, and confirm local HTTP `127.0.0.1:11111` / TCP `127.0.0.1:11112` listeners are running.

### Step F — Terminal `TradeLogin` & Verify `doctor`
Instruct the user to authenticate in their own terminal:
```bash
huasheng auth login
```
Then verify readiness with:
```bash
huasheng --format json doctor
```
When `data.stage == "ready"` and `data.ready == true`, proceed with the user's stock query or trading request.

---

## 3. Manual CLI Config & Environment Variables

```bash
huasheng --format json config path
huasheng --format json config init --host 127.0.0.1 --http-port 11111 --tcp-port 11112 --env prod
huasheng --format json config set timeout 15.0
huasheng --format json config show
```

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
| `HUASHENG_AUTO_TRADE_LOGIN` | `true` | Auto-relogin on read-only `not_logged_in` when `HUASHENG_TRADE_PIN` or saved encrypted PIN is present |
| `HUASHENG_PIN_STORE_BACKEND` | *(auto)* | Override PIN store backend: `encrypted_file`, `keyring`, or `disabled` |
| `HUASHENG_MAX_PRICE_DEVIATION_PCT` | `10.0` | Default max limit-price deviation guard (%) |
| `HUASHENG_NO_IP_DETECT` | `false` | Set `1`/`true` to skip public egress IPv4 detection in offline environments |
| `HUASHENG_SYSTEMD_USER_DIR` | `${XDG_CONFIG_HOME:-~/.config}/systemd/user` | Custom directory for Linux user-level `systemd` unit installation |

---

## 4. Direct Session Commands & Security Rules

```bash
huasheng --format json auth check      # Gateway HTTP/TCP reachability
huasheng --format json auth status     # Gateway + TradeLogin + saved-PIN status
huasheng auth save-pin                 # Optional: verify & save encrypted PIN (OS keyring or AES-256-GCM 0600)
huasheng --format json auth clear-pin  # Delete saved encrypted PIN
printf '%s\n' "$HUASHENG_TRADE_PIN" | huasheng --format json auth login --pin-stdin
huasheng --format json auth logout
```

### Non-Negotiable Security Rules

- **Never** ask the user to type their Trade PIN in chat or pass a PIN on CLI argv (`--pin` does not exist).
- **Never** read, print, or commit `rsa_private_pkcs8.pem`, `gateway-config.xml` (contains mobile / `rememberPasswordCache`), `pin.key`, `pin.enc`, `.env`, or `confirm_hmac.key`.
- Automatic silent `TradeLogin` applies **only to read-only routes** (and `gateway start -d`); mutating trading routes (`MUTATION_ROUTES`) NEVER auto-login or auto-retry and still enforce the `exit 10` confirmation gate.
