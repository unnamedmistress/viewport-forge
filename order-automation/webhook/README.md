# Approval webhook (Google Apps Script)

This is the V1 webhook that the operator hits by clicking **Approve all** or **Reject all** in the weekly approval email. It is a Google Apps Script bound to the same spreadsheet the Python job writes to — no separate hosting, no Cloudflare account, no extra OAuth.

## Why Apps Script (default)

- Zero infra. The script runs inside Google's own quota and is auth'd to the bound sheet automatically.
- Same security envelope as the data: only people with sheet access can see results; no cross-account credentials needed.
- HMAC-signed tokens (matching the Python signer) make the public URL safe to expose.

If you'd rather run a Cloudflare Worker, the contract is the same — verify the token, replay the same audit-log idempotency check, perform the equivalent Sheets API moves. The Python side is unchanged.

## Deploy

1. Open the destination Google Sheet → **Extensions → Apps Script**.
2. Replace `Code.gs` with the contents of `apps-script.gs`.
3. **Project Settings → Script Properties** → add:
   - `APPROVAL_SIGNING_SECRET` — same value as the `APPROVAL_SIGNING_SECRET` env var the Python job uses. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   - `PENDING_TAB`, `ORDERS_TAB`, `MANUAL_FIX_TAB`, `AUDIT_LOG_TAB` — only set if you renamed the tabs from their defaults (`Pending`, `Orders`, `Manual Fix`, `Audit Log`).
4. **Deploy → New deployment → Web app**:
   - Description: `order-automation approval webhook v1`
   - Execute as: **Me**
   - Who has access: **Anyone with the link**
5. Copy the deployed `https://script.google.com/macros/s/.../exec` URL into `config/config.yaml` under `approval.webhook_url`.

## Behavior

- `GET ?t=<token>` validates the HMAC + expiry, then either:
  - `approve`: moves Pending rows for the run_id to **Orders** (with source = `auto · <band> (<conf>) · approved`).
  - `reject`: moves Pending rows for the run_id to **Manual Fix**.
- Idempotent. The Audit Log is checked first; replays return "already processed" without touching the sheet.
- Single-use enforcement comes from the audit-log check, not from any client-side state.

## Rotating the signing secret

1. Generate a new secret.
2. Update `APPROVAL_SIGNING_SECRET` in both Apps Script Script Properties **and** the GitHub Actions secret of the same name.
3. Any in-flight tokens are invalidated — operator will need to re-run the job (or you can re-send the approval email by re-running with the same run_id, but easier to just re-run from the inbox).
