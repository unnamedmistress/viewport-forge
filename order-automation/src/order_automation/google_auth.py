"""Google OAuth credential construction for Gmail + Sheets.

Uses a long-lived user-delegated refresh token issued during one-time setup. The token
is supplied via env var (never committed). The Google client libraries automatically
refresh access tokens on each call.
"""

from __future__ import annotations

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from .config import Secrets

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/spreadsheets",
]


def build_credentials(secrets: Secrets) -> Credentials:
    creds = Credentials(
        token=None,
        refresh_token=secrets.google_oauth_refresh_token,
        client_id=secrets.google_oauth_client_id,
        client_secret=secrets.google_oauth_client_secret,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )
    creds.refresh(Request())
    return creds
