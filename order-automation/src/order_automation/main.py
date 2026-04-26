"""Weekly Monday entry point: fetch -> parse -> normalize -> stage -> email approval."""

from __future__ import annotations

import argparse
import logging
import sys
import traceback
import uuid
from dataclasses import asdict
from datetime import datetime, timezone

from .approval import build_approval_links, compose_approval_email
from .config import AppConfig, Secrets, load_config
from .gmail_client import GmailClient
from .google_auth import build_credentials
from .normalizer import NormalizationResult, NormalizedRow, Normalizer, _band_for
from .parser import parse_attachment
from .sheets_client import SheetsClient

log = logging.getLogger("order_automation")


def run(config: AppConfig, secrets: Secrets, dry_run: bool = False) -> int:
    """Returns process exit code. 0 = success, 1 = failure."""
    run_id = _make_run_id()
    log.info("Starting run %s (dry_run=%s)", run_id, dry_run)

    creds = build_credentials(secrets)
    gmail = GmailClient(creds, config.gmail)
    sheets = SheetsClient(creds, config.sheet)
    sheets.ensure_tabs_and_headers()

    try:
        email = gmail.find_unprocessed_order_email()
    except Exception as e:
        _alert(gmail, config, f"Run {run_id}: Gmail fetch failed", str(e), traceback.format_exc())
        sheets.write_audit(run_id, "fetch_failed", 0, notes=str(e)[:500])
        return 1

    if email is None:
        log.warning("No matching email found.")
        sheets.write_audit(run_id, "no_email_found", 0, notes="search returned zero matches")
        _alert(
            gmail,
            config,
            f"[Orders] No order email received for {run_id}",
            "The Monday automation ran but found no unprocessed order email matching the configured "
            "sender/subject pattern. Check the inbox and the Gmail label settings.",
            "",
        )
        return 0

    if not email.attachments:
        sheets.write_audit(run_id, "no_attachments", 0, email_message_id=email.message_id)
        _alert(
            gmail,
            config,
            f"[Orders] Email had no attachments — run {run_id}",
            f"Email '{email.subject}' from {email.sender} arrived but had no attachments.",
            "",
        )
        return 1

    # V1 supports a single attachment per email. If multiple, parse each and concatenate.
    parsed_list = []
    for att in email.attachments:
        try:
            parsed_list.append(parse_attachment(att))
        except ValueError as e:
            log.warning("Skipping attachment %s: %s", att.filename, e)
    if not parsed_list:
        sheets.write_audit(run_id, "no_parseable_attachments", 0, email_message_id=email.message_id)
        _alert(
            gmail,
            config,
            f"[Orders] No parseable attachments — run {run_id}",
            f"Email had attachments but none were parseable as XLSX/CSV. Files: "
            f"{[a.filename for a in email.attachments]}",
            "",
        )
        return 1
    parsed = parsed_list[0]
    if len(parsed_list) > 1:
        # Merge subsequent files into the first as additional sheets so the normalizer sees them all.
        for extra in parsed_list[1:]:
            parsed.sheets.extend(extra.sheets)

    log.info(
        "Parsed %d sheets, %d total cells, sha256=%s",
        len(parsed.sheets),
        parsed.total_cells,
        parsed.sha256,
    )

    normalizer = Normalizer(
        api_key=secrets.anthropic_api_key,
        claude_config=config.claude,
        confidence_config=config.confidence,
        schema=config.sheet.schema_,
    )
    try:
        result = normalizer.normalize(parsed)
    except Exception as e:
        log.exception("Normalization failed")
        sheets.write_audit(
            run_id,
            "normalization_failed",
            0,
            email_message_id=email.message_id,
            file_checksum=parsed.sha256,
            notes=str(e)[:500],
        )
        _alert(
            gmail,
            config,
            f"[Orders] Normalization failed — manual entry needed for {run_id}",
            f"Anthropic call failed after retries: {e}\n\n"
            f"Manual entry is needed for this week. Original email message id: {email.message_id}.",
            traceback.format_exc(),
        )
        return 1

    log.info(
        "Normalized %d rows (%d high / %d medium / %d low). Tokens in/out: %d/%d",
        len(result.rows),
        len(result.high),
        len(result.medium),
        len(result.low),
        result.input_tokens,
        result.output_tokens,
    )

    if dry_run:
        _print_dry_run(result)
        sheets.write_audit(
            run_id,
            "dry_run",
            len(result.rows),
            email_message_id=email.message_id,
            file_checksum=parsed.sha256,
            notes=f"high={len(result.high)} med={len(result.medium)} low={len(result.low)}",
        )
        return 0

    # Stage approval-eligible rows (high + medium) in Pending; low-confidence go straight
    # to Manual Fix and never appear in the approval email (FR-3.3).
    eligible = [_to_dict(r) for r in (result.high + result.medium)]
    sheets.append_pending(eligible, run_id=run_id)
    sheets.append_low_confidence_to_manual_fix(
        [_to_dict(r) for r in result.low], run_id=run_id
    )
    sheets.write_audit(
        run_id,
        "staged",
        len(eligible),
        email_message_id=email.message_id,
        file_checksum=parsed.sha256,
        notes=f"high={len(result.high)} med={len(result.medium)} low={len(result.low)}",
    )

    if not eligible:
        # Nothing to approve; everything went to Manual Fix.
        _alert(
            gmail,
            config,
            f"[Orders] All rows low-confidence — run {run_id}",
            "Every row in this week's order email landed below the confidence threshold and was "
            "routed to the Manual Fix tab. Open the sheet to review.",
            "",
        )
        gmail.mark_processed(email.message_id)
        return 0

    if not config.approval.webhook_url:
        # Phase 1 mode: no webhook deployed yet. Skip approval email; rows stay in Pending.
        log.warning(
            "approval.webhook_url is empty — skipping approval email. "
            "Rows are staged in Pending tab for manual review."
        )
        sheets.write_audit(
            run_id,
            "approval_email_skipped",
            len(eligible),
            email_message_id=email.message_id,
            file_checksum=parsed.sha256,
            notes="webhook_url not configured (Phase 1 mode)",
        )
        gmail.mark_processed(email.message_id)
        return 0

    approve_url, reject_url = build_approval_links(
        webhook_url=config.approval.webhook_url,
        run_id=run_id,
        secret=secrets.approval_signing_secret,
        ttl_hours=config.approval.token_ttl_hours,
    )
    summary = _build_summary(result)
    subject, html_body, text_body = compose_approval_email(
        run_id=run_id,
        summary=summary,
        approve_url=approve_url,
        reject_url=reject_url,
        ttl_hours=config.approval.token_ttl_hours,
    )
    sent_id = gmail.send_html_email(config.operator.email, subject, html_body, text_body)
    sheets.write_audit(
        run_id,
        "approval_email_sent",
        len(eligible),
        email_message_id=email.message_id,
        file_checksum=parsed.sha256,
        notes=f"approval_msg_id={sent_id}",
    )
    gmail.mark_processed(email.message_id)
    log.info("Approval email sent to %s (msg id %s)", config.operator.email, sent_id)
    return 0


def _to_dict(r: NormalizedRow) -> dict:
    d = asdict(r)
    d["band"] = _band_for(r.confidence)
    return d


def _build_summary(result: NormalizationResult) -> dict:
    preview = []
    for r in result.high + result.medium:
        v = r.values
        preview.append(
            {
                "customer": v.get("customer_name", ""),
                "sku": v.get("sku", ""),
                "quantity": v.get("quantity", ""),
                "ship_date": v.get("ship_date", ""),
                "band": _band_for(r.confidence),
                "confidence": r.confidence,
                "flags": r.flags,
            }
        )
    return {
        "high_count": len(result.high),
        "medium_count": len(result.medium),
        "low_count": len(result.low),
        "preview_rows": preview,
    }


def _print_dry_run(result: NormalizationResult) -> None:
    print("=== DRY RUN: normalized rows ===")
    for i, r in enumerate(result.rows):
        print(f"\n[{i + 1}] confidence={r.confidence:.2f} band={_band_for(r.confidence)}")
        print(f"    flags: {r.flags}")
        print(f"    reason: {r.reasoning}")
        print(f"    values: {r.values}")


def _alert(gmail: GmailClient, config: AppConfig, subject: str, body: str, trace: str) -> None:
    try:
        text = body + (f"\n\n--- traceback ---\n{trace}" if trace else "")
        html_body = f"<pre style='font-family:monospace;white-space:pre-wrap'>{text}</pre>"
        gmail.send_html_email(config.operator.email, subject, html_body, text)
    except Exception:
        log.exception("Failed to send alert email")


def _make_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]


def cli() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    p = argparse.ArgumentParser(description="Run the weekly Monday order automation.")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse + normalize but do not write to the Sheet or send any email.",
    )
    args = p.parse_args()
    config = load_config()
    secrets = Secrets.from_env()
    return run(config, secrets, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(cli())
