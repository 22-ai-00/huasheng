# Security Policy

## Credential & Key Hygiene

`huasheng` connects to a local or self-hosted `HSOpenAPIGateway` instance and handles trading operations. Follow these security practices at all times:

1. **Never commit credentials or keys**: Do not commit `.env`, `config.toml`, `config.xml`, RSA private keys (`*.pem`, `*.key`, `*.p8`), trade PINs, mobile numbers, or account identifiers.
2. **Restrict permissions**: Configuration files (`config.toml`) and state files (`confirm_hmac.key`) are created with `0700` directory permissions and `0600` file permissions.
3. **Loopback binding**: Keep `HSOpenAPIGateway` bound to `127.0.0.1` unless secured inside an encrypted private network/tunnel, as the Gateway HTTP RPC interface operates over plain HTTP without TLS.
4. **AI / Automation safety gates**: Mutating CLI commands enforce a confirmation gate (`exit 10`) unless `--dry-run`, `--yes`, or a short-lived HMAC-signed `--confirm <TOKEN>` is explicitly provided. Live mutations never auto-retry on network timeout (`AmbiguousOrderError`).
5. **PIN handling**: Prefer `huasheng auth login --pin-stdin`, interactive masked input, or an ephemeral `HUASHENG_TRADE_PIN` environment variable rather than shell command arguments.

## Reporting a Vulnerability

If you discover a security vulnerability in this repository:

- **Do not** open a public GitHub issue with exploit details or sensitive traces.
- Please report privately via GitHub Security Advisories ("Report a vulnerability" in the repository Security tab) or contact the maintainers directly.
- Include a clear description, reproduction steps (using mock/synthetic data only), and impact assessment.
