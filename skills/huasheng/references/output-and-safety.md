# JSON Output Contract, Exit Codes & High-Risk Safety Gate

All AI invocations should pass `--format json` (also the automatic default when stdout is not a TTY).

---

## 1. JSON Output Envelope (`--format json`)

Success and error payloads have distinct structures and write to different streams:

### Success (`stdout`, exit code `0`)

```json
{
  "ok": true,
  "data": { "...": "..." },
  "meta": {
    "command": "quote",
    "env": "prod",
    "dry_run": false,
    "count": 1
  }
}
```

### Error (`stderr`, non-zero exit code)

```json
{
  "ok": false,
  "error": {
    "type": "confirmation|authorization|validation|gateway|upstream|ambiguous_order|symbol",
    "subtype": "confirmation_required|not_logged_in|...",
    "code": "1012",
    "message": "...",
    "hint": "...",
    "risk": "high-risk-write",
    "action": "order buy",
    "details": {}
  }
}
```

> **CRITICAL RULE**: Always judge success using `ok == true` (or process exit code `0`). **NEVER** check `code == 0`—success envelopes have no top-level `code` field; `code` only appears inside `error` for upstream numeric codes (`1002`, `1007`, `1011`, `1012`, `1015`, `1016`, `1018`).

---

## 2. Exit Code Table

| Exit Code | Meaning | Typical `error.type` | AI Action |
|---|---|---|---|
| `0` | Success (including `--dry-run` preview) | — | Parse `stdout` JSON (`ok == true`). |
| `1` | General / gateway / upstream / ambiguous order error | `gateway`, `upstream`, `ambiguous_order` | Inspect `error.code`, `error.message`, `error.hint`. For `ambiguous_order`, run Section 4 reconciliation before retrying! |
| `2` | Invalid CLI usage, pre-trade validation failure, or unknown/ambiguous symbol | `validation`, `symbol` | Fix parameters (`suggestions`, lot size, price, confirm token) and retry or report to user. |
| `3` | Auth / `TradeLogin` required (`1012`) | `authorization` | Ask user to authenticate via `huasheng auth login --pin-stdin` (see `setup-and-auth.md`). |
| `10` | **High-risk confirmation gate (`confirmation_required`)** | `confirmation` | **STOP** and follow Section 3 approval protocol. |

---

## 3. High-Risk Approval Protocol (`exit 10`)

Every live mutating command (`order buy|sell|place|take-profit|stop-loss|trailing-stop|modify|cancel|batch-cancel|cancel-all`, `algo place|modify|cancel|cancel-sub|action`, `futures place|modify|cancel`, or mutating `raw`) is guarded by a mandatory confirmation gate.

If invoked without `--dry-run`, `--yes`, or a valid `--confirm <TOKEN>`, the CLI sends **zero HTTP requests** to the Gateway and exits `10` with:

```json
{
  "ok": false,
  "error": {
    "type": "confirmation",
    "subtype": "confirmation_required",
    "message": "order buy requires confirmation",
    "hint": "re-run with --dry-run to preview, or add --yes (or --confirm <TOKEN>) after explicit user confirmation",
    "risk": "high-risk-write",
    "action": "order buy",
    "details": {}
  }
}
```

### Mandatory 4-Step Workflow

1. **Preview with `--dry-run`**: Run the exact command with `--dry-run` first (exits `0`, sends zero live orders, validates symbol/lot/price/buying power, and returns a signed cross-process `confirm_token` valid for 300 seconds).
2. **Confirm with the User**: Present:
   - `action` and `risk: "high-risk-write"`
   - Exact symbol, side, quantity, price, order type, session, estimated order value, and any pre-trade warnings
   - Wait for the user's **explicit** approval.
3. **Execute After Explicit Approval**: Re-run the exact same command parameters with `--confirm <TOKEN>` (preferred—cryptographically bound to the exact normalized action and parameters) or `--yes` appended to argv.
4. **If Rejected**: Abort immediately; do not alter parameters or retry.

### Strictly Forbidden

- **NEVER** silently append `--yes` or `--confirm` to bypass exit code `10`.
- **NEVER** treat `exit 10` as a transient or network error.
- **NEVER** execute a live trade if any parameter (symbol, side, qty, price, order type, session) changed after user confirmation—re-run `--dry-run` and re-confirm instead.
- **NEVER** build shell strings (`sh -c ...`) with untrusted input; pass arguments as an argv array.

---

## 4. `AmbiguousOrderError` Reconciliation Protocol (ADR-0003)

All 12 state-mutating routes execute **strictly 1 outbound HTTP attempt**—even on timeout or connection drop—to prevent duplicate live orders.

If a mutation command fails with `error.type == "ambiguous_order"` (exit `1`):

1. **DO NOT** immediately resubmit the order.
2. Reconcile state first:
   ```bash
   huasheng --format json order list --market <MARKET>
   huasheng --format json order executions --market <MARKET>
   # Or for algo / futures:
   huasheng --format json algo list --start <YYYYMMDD> --end <YYYYMMDD> --market <MARKET>
   huasheng --format json futures orders
   ```
3. Report the reconciled order status to the user before taking any further action.
