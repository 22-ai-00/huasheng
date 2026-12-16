# Security Policy

## Credential & Key Hygiene

`huasheng` connects to a local or self-hosted `HSOpenAPIGateway` instance and handles trading operations. Follow these security practices at all times:

1. **Never commit credentials or keys**: Do not commit `.env`, `config.toml`, `config.xml`, `gateway-config.xml`, RSA private keys (`rsa_private_pkcs8.pem`, `*.pem`, `*.key`, `*.p8`), `pin.key`, `pin.enc`, `rememberPasswordCache`, trade PINs, mobile numbers, or account identifiers.
2. **Restrict permissions & sanitize logs**: Sensitive config and state files (`config.toml`, `gateway-config.xml`, `rsa_private_pkcs8.pem`, `confirm_hmac.key`, `pin.key`, `pin.enc`, `gateway-console.log`, `gateway.pid`) are created with `0700` directory permissions and `0600` file permissions. `huasheng gateway logs` automatically redacts common credential patterns before output.
3. **Loopback binding**: Keep `HSOpenAPIGateway` bound to `127.0.0.1` unless secured inside an encrypted private network/tunnel, as the Gateway HTTP RPC interface operates over plain HTTP without TLS.
4. **AI / Automation safety gates**: Mutating CLI commands enforce a confirmation gate (`exit 10`) unless `--dry-run`, `--yes`, or a short-lived HMAC-signed `--confirm <TOKEN>` is explicitly provided. Live mutations never auto-retry on network timeout (`AmbiguousOrderError`) and never auto-relogin.
5. **PIN handling**: Prefer `huasheng auth login --pin-stdin`, interactive masked input, `huasheng auth save-pin` (opt-in OS keyring or local AES-256-GCM `0600` file), or an ephemeral `HUASHENG_TRADE_PIN` environment variable rather than shell command arguments.

## Reporting a Vulnerability

If you discover a security vulnerability in this repository:

- **Do not** open a public GitHub issue with exploit details or sensitive traces.
- Please report privately via GitHub Security Advisories ("Report a vulnerability" in the repository Security tab) or contact the maintainers directly.
- Include a clear description, reproduction steps (using mock/synthetic data only), and impact assessment.
