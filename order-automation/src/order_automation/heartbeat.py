"""Heartbeat job. Runs Monday 12:00 (operator TZ).

Verifies the main job ran and reached a terminal-positive state today. If not,
sends an alert email by 12:30. Pure read against the Audit Log tab — no risk of
mutating the sheet.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone

from .config import AppConfig, Secrets, load_config
from .gmail_client import GmailClient
from .google_auth import build_credentials
from .sheets_client import SheetsClient

log = logging.getLogger("order_automation.heartbeat")

# Audit actions that mean "the main job got far enough today that we're not silent".
# `staged`, `approval_email_sent`, `dry_run`, `no_email_found`, and
# `approval_email_skipped` are all acceptable terminal states for a Monday morning run.
HEALTHY_ACTIONS = {
    "staged",
    "approval_email_sent",
    "dry_run",
    "no_email_found",
    "approval_email_skipped",
    "all_low_confidence",
}


def run(config: AppConfig, secrets: Secrets) -> int:
    creds = build_credentials(secrets)
    gmail = GmailClient(creds, config.gmail)
    sheets = SheetsClient(creds, config.sheet)

    # Window: last 12 hours covers the Mon 8am -> Mon 12pm window with slack for clock skew.
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    latest = sheets.latest_audit_action(after_iso=cutoff)

    if latest is None:
        log.warning("No audit-log entries since %s — main job did not run.", cutoff)
        _send_alert(
            gmail,
            config.operator.email,
            "[Orders] Heartbeat: main job did not run",
            f"The Monday automation has no Audit Log entries since {cutoff}. The cron may have "
            "failed to start, or OAuth tokens may have been revoked. Check the GitHub Actions "
            "run history and re-auth if needed.",
        )
        return 1

    action = latest.get("action", "")
    if action in HEALTHY_ACTIONS:
        log.info("Heartbeat OK: latest action is %s (run %s).", action, latest.get("run_id"))
        return 0

    # Anything else (fetch_failed, normalization_failed, no_attachments, etc.) is a known failure
    # and the main job already alerted — but we still send a heartbeat reminder so the operator
    # doesn't miss it.
    log.warning("Heartbeat: latest action %s indicates failure.", action)
    _send_alert(
        gmail,
        config.operator.email,
        f"[Orders] Heartbeat: last run ended in '{action}'",
        f"The most recent main-job action was '{action}' for run {latest.get('run_id')}. "
        f"Notes: {latest.get('notes', '')}. Manual entry may be needed this week.",
    )
    return 1


def _send_alert(gmail: GmailClient, to: str, subject: str, body: str) -> None:
    try:
        gmail.send_html_email(
            to,
            subject,
            f"<pre style='font-family:monospace;white-space:pre-wrap'>{body}</pre>",
            body,
        )
    except Exception:
        log.exception("Heartbeat alert send failed")


def cli() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    argparse.ArgumentParser(description="Run the heartbeat verification job.").parse_args()
    config = load_config()
    secrets = Secrets.from_env()
    return run(config, secrets)


if __name__ == "__main__":
    sys.exit(cli())
