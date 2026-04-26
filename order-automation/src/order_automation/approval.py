"""Approval token signing + email composition.

Token format (URL-safe, single-use):
    base64url(payload).base64url(hmac_sha256(secret, payload))
where payload = JSON {"run_id": str, "action": "approve"|"reject", "exp": unix_ts}.

Single-use is enforced server-side by the Apps Script webhook checking the Audit Log
for a prior matching action on the same run_id.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import time
from dataclasses import dataclass


@dataclass
class TokenPayload:
    run_id: str
    action: str  # "approve" or "reject"
    exp: int  # unix timestamp


def sign_token(payload: TokenPayload, secret: str) -> str:
    body = json.dumps(
        {"run_id": payload.run_id, "action": payload.action, "exp": payload.exp},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return _b64(body) + "." + _b64(sig)


def verify_token(token: str, secret: str) -> TokenPayload:
    try:
        body_b64, sig_b64 = token.split(".", 1)
        body = _unb64(body_b64)
        sig = _unb64(sig_b64)
    except (ValueError, Exception) as e:
        raise ValueError(f"Malformed token: {e}")
    expected = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("Bad signature")
    data = json.loads(body)
    payload = TokenPayload(run_id=data["run_id"], action=data["action"], exp=int(data["exp"]))
    if payload.action not in ("approve", "reject"):
        raise ValueError(f"Bad action: {payload.action}")
    if payload.exp < int(time.time()):
        raise ValueError("Token expired")
    return payload


def build_approval_links(
    webhook_url: str,
    run_id: str,
    secret: str,
    ttl_hours: int,
) -> tuple[str, str]:
    exp = int(time.time()) + ttl_hours * 3600
    approve = sign_token(TokenPayload(run_id=run_id, action="approve", exp=exp), secret)
    reject = sign_token(TokenPayload(run_id=run_id, action="reject", exp=exp), secret)
    sep = "&" if "?" in webhook_url else "?"
    return f"{webhook_url}{sep}t={approve}", f"{webhook_url}{sep}t={reject}"


def compose_approval_email(
    run_id: str,
    summary: dict,
    approve_url: str,
    reject_url: str,
    ttl_hours: int,
) -> tuple[str, str, str]:
    """Return (subject, html_body, text_body)."""
    high_count = summary["high_count"]
    medium_count = summary["medium_count"]
    low_count = summary["low_count"]
    rows_preview = summary["preview_rows"]  # list[dict]

    subject = (
        f"[Orders] Approve weekly batch — {high_count} high, "
        f"{medium_count} medium, {low_count} low"
    )

    rows_html = "".join(
        "<tr>"
        f"<td>{html.escape(str(r.get('customer', '')))}</td>"
        f"<td>{html.escape(str(r.get('sku', '')))}</td>"
        f"<td>{html.escape(str(r.get('quantity', '')))}</td>"
        f"<td>{html.escape(str(r.get('ship_date', '')))}</td>"
        f"<td>{html.escape(r['band'])} ({r['confidence']:.2f})</td>"
        f"<td>{html.escape(', '.join(r.get('flags', [])))}</td>"
        "</tr>"
        for r in rows_preview
    )
    html_body = f"""\
<!doctype html>
<html><body style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:720px;margin:0 auto;padding:24px;color:#111">
<h2 style="margin:0 0 8px">Weekly orders ready for approval</h2>
<p style="margin:0 0 16px;color:#555">Run <code>{html.escape(run_id)}</code></p>
<p>
  <strong>{high_count}</strong> high-confidence,
  <strong>{medium_count}</strong> medium-confidence,
  <strong>{low_count}</strong> low-confidence (auto-routed to Manual Fix).
</p>
<table cellpadding="6" cellspacing="0" border="1" style="border-collapse:collapse;border-color:#ddd;width:100%;margin:16px 0">
  <thead style="background:#f5f5f5">
    <tr><th align="left">Customer</th><th align="left">SKU</th><th align="left">Qty</th><th align="left">Ship</th><th align="left">Confidence</th><th align="left">Flags</th></tr>
  </thead>
  <tbody>{rows_html}</tbody>
</table>
<p>Approving promotes high+medium rows to <em>Orders</em>. Low-confidence rows stay in <em>Manual Fix</em> regardless.</p>
<p style="margin:24px 0">
  <a href="{html.escape(approve_url)}" style="background:#16a34a;color:#fff;padding:12px 20px;border-radius:6px;text-decoration:none;font-weight:600;margin-right:12px">Approve all</a>
  <a href="{html.escape(reject_url)}" style="background:#dc2626;color:#fff;padding:12px 20px;border-radius:6px;text-decoration:none;font-weight:600">Reject all</a>
</p>
<p style="color:#888;font-size:12px">Links expire in {ttl_hours} hours. Single-use.</p>
</body></html>
"""
    preview_text = "\n".join(
        f"- {r.get('customer','')} | {r.get('sku','')} | qty {r.get('quantity','')} | "
        f"ship {r.get('ship_date','')} | {r['band']} ({r['confidence']:.2f})"
        for r in rows_preview
    )
    text_body = (
        f"Weekly orders ready for approval (run {run_id})\n\n"
        f"{high_count} high, {medium_count} medium, {low_count} low.\n\n"
        f"Preview:\n{preview_text}\n\n"
        f"Approve: {approve_url}\nReject: {reject_url}\n\n"
        f"Links expire in {ttl_hours} hours.\n"
    )
    return subject, html_body, text_body


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)
