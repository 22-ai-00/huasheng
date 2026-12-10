# Contributing to huasheng

Thank you for contributing to `huasheng`!

## Development Setup

```bash
uv sync --dev
```

## Quality Checks

All changes must pass linting, typechecking, and the offline mock-gateway test suite without requiring real Huasheng credentials:

```bash
uv run ruff check src tests
uv run mypy src
uv run pytest -q
```

## Guidelines

1. **Zero Secrets**: Never commit real credentials, RSA private keys, mobile numbers, trade PINs, tokens, or personal account data.
2. **Protocol Grounding**: All endpoints, enums, request/response schemas, and Protobuf fields must match the official Huasheng OpenAPI specification (`http://quant-open.hstong.com/api-docs/`).
3. **Safety First**: Preserve the ADR-0003 closed-set no-auto-retry invariant on `MUTATION_ROUTES`, pre-trade validation checks, and the CLI confirmation gate.
4. **Tests**: Add offline unit or mock-gateway tests for new behavior and run the full verification suite before opening a pull request.
