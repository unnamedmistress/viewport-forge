"""Gmail interactions: fetch matching unprocessed orders email, label it, send approval/alert mail."""

from __future__ import annotations

import base64
import hashlib
import logging
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .config import GmailConfig

log = logging.getLogger(__name__)


@dataclass
class EmailAttachment:
    filename: str
    mime_type: str
    data: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass
class FetchedEmail:
    message_id: str
    thread_id: str
    sender: str
    subject: str
    received_iso: str
    attachments: list[EmailAttachment]


class GmailClient:
    def __init__(self, credentials: Credentials, gmail_config: GmailConfig):
        self._svc = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        self._cfg = gmail_config

    def find_unprocessed_order_email(self) -> FetchedEmail | None:
        """Return the most recent email that matches sender/subject and lacks the processed label."""
        query_parts = [self._cfg.search_window, "has:attachment"]
        if self._cfg.sender_pattern:
            query_parts.append(f'from:"{self._cfg.sender_pattern}"')
        if self._cfg.subject_pattern:
            query_parts.append(f'subject:"{self._cfg.subject_pattern}"')
        label_id = self._ensure_processed_label()
        query_parts.append(f"-label:{self._cfg.processed_label}")
        query = " ".join(query_parts)
        log.info("Gmail search query: %s", query)

        resp = self._svc.users().messages().list(userId="me", q=query, maxResults=5).execute()
        messages = resp.get("messages", [])
        if not messages:
            # Fallback to sender-only if subject filtering yielded nothing.
            if self._cfg.subject_pattern and self._cfg.sender_pattern:
                log.info("No subject match; retrying with sender-only query.")
                fallback = " ".join(
                    [
                        self._cfg.search_window,
                        "has:attachment",
                        f'from:"{self._cfg.sender_pattern}"',
                        f"-label:{self._cfg.processed_label}",
                    ]
                )
                resp = (
                    self._svc.users()
                    .messages()
                    .list(userId="me", q=fallback, maxResults=5)
                    .execute()
                )
                messages = resp.get("messages", [])
        if not messages:
            return None

        # Pick the most recent (Gmail orders results by recency by default).
        msg_id = messages[0]["id"]
        return self._fetch_email(msg_id, label_id_for_processed=label_id)

    def _fetch_email(self, msg_id: str, label_id_for_processed: str) -> FetchedEmail:
        full = (
            self._svc.users()
            .messages()
            .get(userId="me", id=msg_id, format="full")
            .execute()
        )
        headers = {h["name"].lower(): h["value"] for h in full.get("payload", {}).get("headers", [])}
        attachments = self._extract_attachments(msg_id, full.get("payload", {}))
        return FetchedEmail(
            message_id=msg_id,
            thread_id=full.get("threadId", ""),
            sender=headers.get("from", ""),
            subject=headers.get("subject", ""),
            received_iso=headers.get("date", ""),
            attachments=attachments,
        )

    def _extract_attachments(self, msg_id: str, payload: dict) -> list[EmailAttachment]:
        out: list[EmailAttachment] = []
        for part in self._iter_parts(payload):
            filename = part.get("filename") or ""
            if not filename:
                continue
            body = part.get("body", {})
            if "attachmentId" in body:
                att = (
                    self._svc.users()
                    .messages()
                    .attachments()
                    .get(userId="me", messageId=msg_id, id=body["attachmentId"])
                    .execute()
                )
                data = base64.urlsafe_b64decode(att["data"])
            elif "data" in body:
                data = base64.urlsafe_b64decode(body["data"])
            else:
                continue
            out.append(
                EmailAttachment(
                    filename=filename,
                    mime_type=part.get("mimeType", "application/octet-stream"),
                    data=data,
                )
            )
        return out

    def _iter_parts(self, payload: dict):
        if "parts" in payload:
            for p in payload["parts"]:
                yield from self._iter_parts(p)
        else:
            yield payload

    def _ensure_processed_label(self) -> str:
        """Return label id, creating the label on first use."""
        labels = self._svc.users().labels().list(userId="me").execute().get("labels", [])
        for lbl in labels:
            if lbl["name"] == self._cfg.processed_label:
                return lbl["id"]
        created = (
            self._svc.users()
            .labels()
            .create(
                userId="me",
                body={
                    "name": self._cfg.processed_label,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                },
            )
            .execute()
        )
        return created["id"]

    def mark_processed(self, message_id: str) -> None:
        label_id = self._ensure_processed_label()
        try:
            self._svc.users().messages().modify(
                userId="me",
                id=message_id,
                body={"addLabelIds": [label_id], "removeLabelIds": ["UNREAD"]},
            ).execute()
        except HttpError as e:
            log.warning("Failed to label message %s: %s", message_id, e)

    def send_html_email(self, to: str, subject: str, html_body: str, text_body: str) -> str:
        msg = MIMEMultipart("alternative")
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        sent = self._svc.users().messages().send(userId="me", body={"raw": raw}).execute()
        return sent.get("id", "")
