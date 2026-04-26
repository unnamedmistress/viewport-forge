"""Runtime configuration loaded from YAML + environment variables.

Layout:
- Static, operator-editable settings live in config/config.yaml.
- Secrets (OAuth tokens, API keys, signing secret) live exclusively in environment
  variables. The Action workflow injects them from encrypted GitHub secrets; locally
  they come from a .env file the operator never commits.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator


REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "config.yaml"


class SchemaField(BaseModel):
    name: str
    type: str
    description: str = ""


class SheetConfig(BaseModel):
    spreadsheet_id: str
    tabs: dict[str, str]
    schema_: list[SchemaField] = Field(alias="schema")

    @field_validator("tabs")
    @classmethod
    def _required_tabs(cls, v: dict[str, str]) -> dict[str, str]:
        for required in ("pending", "orders", "manual_fix", "audit_log"):
            if required not in v:
                raise ValueError(f"sheet.tabs.{required} is required")
        return v


class GmailConfig(BaseModel):
    sender_pattern: str = ""
    subject_pattern: str = ""
    processed_label: str = "order-automation/processed"
    search_window: str = "newer_than:7d"


class OperatorConfig(BaseModel):
    email: str
    timezone: str = "UTC"


class ConfidenceConfig(BaseModel):
    high_threshold: float = 0.85
    medium_threshold: float = 0.60
    max_tokens_per_run: int = 50_000


class ApprovalConfig(BaseModel):
    token_ttl_hours: int = 48
    reminder_hours: int = 33
    escalation_hours: int = 49
    webhook_url: str = ""


class ClaudeConfig(BaseModel):
    model: str = "claude-sonnet-4-6"
    max_tokens: int = 8000
    retry_attempts: int = 4
    retry_initial_delay_seconds: int = 5


class AppConfig(BaseModel):
    operator: OperatorConfig
    gmail: GmailConfig
    sheet: SheetConfig
    confidence: ConfidenceConfig = ConfidenceConfig()
    approval: ApprovalConfig = ApprovalConfig()
    claude: ClaudeConfig = ClaudeConfig()


@dataclass(frozen=True)
class Secrets:
    """Secrets sourced from environment. Missing values surface at first-use sites."""

    anthropic_api_key: str
    google_oauth_client_id: str
    google_oauth_client_secret: str
    google_oauth_refresh_token: str
    approval_signing_secret: str

    @classmethod
    def from_env(cls) -> "Secrets":
        def _req(name: str) -> str:
            v = os.environ.get(name, "")
            if not v:
                raise RuntimeError(f"Missing required env var: {name}")
            return v

        return cls(
            anthropic_api_key=_req("ANTHROPIC_API_KEY"),
            google_oauth_client_id=_req("GOOGLE_OAUTH_CLIENT_ID"),
            google_oauth_client_secret=_req("GOOGLE_OAUTH_CLIENT_SECRET"),
            google_oauth_refresh_token=_req("GOOGLE_OAUTH_REFRESH_TOKEN"),
            approval_signing_secret=_req("APPROVAL_SIGNING_SECRET"),
        )


def load_config(path: Path | None = None) -> AppConfig:
    """Load and validate config.yaml. Path can be overridden via ORDER_AUTOMATION_CONFIG_PATH."""
    if path is None:
        env_path = os.environ.get("ORDER_AUTOMATION_CONFIG_PATH")
        path = Path(env_path) if env_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found at {path}. Copy config/config.example.yaml to config/config.yaml."
        )
    with path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return AppConfig.model_validate(raw)
