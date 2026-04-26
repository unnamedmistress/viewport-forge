"""Google Sheets I/O. Owns four tabs: Pending, Orders, Manual Fix, Audit Log."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from .config import SchemaField, SheetConfig

log = logging.getLogger(__name__)

AUDIT_HEADERS = [
    "timestamp_utc",
    "run_id",
    "action",
    "row_count",
    "email_message_id",
    "file_checksum",
    "notes",
]


@dataclass
class SheetRow:
    """A row destined for the Pending or Orders tab. Stored values are stringified for Sheets."""

    values: list[str]


class SheetsClient:
    def __init__(self, credentials: Credentials, sheet_config: SheetConfig):
        self._svc = build("sheets", "v4", credentials=credentials, cache_discovery=False)
        self._cfg = sheet_config

    def ensure_tabs_and_headers(self) -> None:
        meta = (
            self._svc.spreadsheets()
            .get(spreadsheetId=self._cfg.spreadsheet_id, includeGridData=False)
            .execute()
        )
        existing = {s["properties"]["title"] for s in meta.get("sheets", [])}
        requests: list[dict] = []
        for tab_name in self._cfg.tabs.values():
            if tab_name not in existing:
                requests.append({"addSheet": {"properties": {"title": tab_name}}})
        if requests:
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=self._cfg.spreadsheet_id, body={"requests": requests}
            ).execute()

        # Write headers if first row is empty.
        self._write_headers_if_missing(self._cfg.tabs["pending"], self._row_headers() + ["confidence", "band", "flags", "reasoning", "source_locator", "run_id"])
        self._write_headers_if_missing(self._cfg.tabs["orders"], self._row_headers() + ["source", "run_id", "approved_at_utc"])
        self._write_headers_if_missing(self._cfg.tabs["manual_fix"], self._row_headers() + ["confidence", "band", "flags", "reasoning", "source_locator", "run_id", "moved_at_utc", "reason"])
        self._write_headers_if_missing(self._cfg.tabs["audit_log"], AUDIT_HEADERS)

    def _row_headers(self) -> list[str]:
        return [f.name for f in self._cfg.schema_]

    def _write_headers_if_missing(self, tab: str, headers: list[str]) -> None:
        result = (
            self._svc.spreadsheets()
            .values()
            .get(spreadsheetId=self._cfg.spreadsheet_id, range=f"{tab}!1:1")
            .execute()
        )
        if result.get("values"):
            return
        self._svc.spreadsheets().values().update(
            spreadsheetId=self._cfg.spreadsheet_id,
            range=f"{tab}!A1",
            valueInputOption="RAW",
            body={"values": [headers]},
        ).execute()

    def append_pending(
        self,
        normalized_rows: list[dict[str, Any]],
        run_id: str,
    ) -> None:
        """Stage normalized rows in the Pending tab. normalized_rows are per-row dicts."""
        if not normalized_rows:
            return
        rows = []
        for nr in normalized_rows:
            rows.append(
                self._values_in_schema_order(nr["values"])
                + [
                    f"{nr['confidence']:.2f}",
                    nr["band"],
                    ",".join(nr.get("flags", [])),
                    nr.get("reasoning", ""),
                    nr.get("source_locator", ""),
                    run_id,
                ]
            )
        self._append(self._cfg.tabs["pending"], rows)

    def move_pending_to_orders(self, run_id: str, source_band_label: str) -> int:
        """Promote staged rows for a run_id from Pending to Orders. Returns row count promoted."""
        pending_tab = self._cfg.tabs["pending"]
        orders_tab = self._cfg.tabs["orders"]
        rows, row_indices = self._read_run_rows(pending_tab, run_id)
        if not rows:
            return 0
        approved_at = _utc_now_iso()
        out_rows = []
        schema_len = len(self._row_headers())
        for r in rows:
            schema_part = r[:schema_len]
            confidence = r[schema_len] if len(r) > schema_len else ""
            band = r[schema_len + 1] if len(r) > schema_len + 1 else ""
            source = f"auto · {band} ({confidence}) · {source_band_label}"
            out_rows.append(schema_part + [source, run_id, approved_at])
        self._append(orders_tab, out_rows)
        self._delete_rows(pending_tab, row_indices)
        return len(out_rows)

    def move_pending_to_manual_fix(self, run_id: str, reason: str) -> int:
        pending_tab = self._cfg.tabs["pending"]
        fix_tab = self._cfg.tabs["manual_fix"]
        rows, row_indices = self._read_run_rows(pending_tab, run_id)
        if not rows:
            return 0
        moved_at = _utc_now_iso()
        out_rows = [r + [moved_at, reason] for r in rows]
        self._append(fix_tab, out_rows)
        self._delete_rows(pending_tab, row_indices)
        return len(out_rows)

    def append_low_confidence_to_manual_fix(
        self,
        normalized_rows: list[dict[str, Any]],
        run_id: str,
        reason: str = "low_confidence_auto_routed",
    ) -> None:
        if not normalized_rows:
            return
        moved_at = _utc_now_iso()
        rows = []
        for nr in normalized_rows:
            rows.append(
                self._values_in_schema_order(nr["values"])
                + [
                    f"{nr['confidence']:.2f}",
                    nr["band"],
                    ",".join(nr.get("flags", [])),
                    nr.get("reasoning", ""),
                    nr.get("source_locator", ""),
                    run_id,
                    moved_at,
                    reason,
                ]
            )
        self._append(self._cfg.tabs["manual_fix"], rows)

    def write_audit(
        self,
        run_id: str,
        action: str,
        row_count: int,
        email_message_id: str = "",
        file_checksum: str = "",
        notes: str = "",
    ) -> None:
        self._append(
            self._cfg.tabs["audit_log"],
            [[
                _utc_now_iso(),
                run_id,
                action,
                str(row_count),
                email_message_id,
                file_checksum,
                notes,
            ]],
        )

    def latest_audit_action(self, after_iso: str | None = None) -> dict | None:
        """Return the most recent audit-log entry (or after a given ISO timestamp)."""
        result = (
            self._svc.spreadsheets()
            .values()
            .get(
                spreadsheetId=self._cfg.spreadsheet_id,
                range=f"{self._cfg.tabs['audit_log']}!A2:G",
            )
            .execute()
        )
        rows = result.get("values", [])
        if not rows:
            return None
        rows.sort(key=lambda r: r[0] if r else "", reverse=True)
        for row in rows:
            if not row:
                continue
            if after_iso and row[0] < after_iso:
                continue
            keys = AUDIT_HEADERS
            return {keys[i]: (row[i] if i < len(row) else "") for i in range(len(keys))}
        return None

    # --- internals ---

    def _values_in_schema_order(self, values: dict[str, Any]) -> list[str]:
        out: list[str] = []
        for f in self._cfg.schema_:
            v = values.get(f.name, "")
            out.append("" if v is None else str(v))
        return out

    def _append(self, tab: str, rows: list[list[str]]) -> None:
        if not rows:
            return
        self._svc.spreadsheets().values().append(
            spreadsheetId=self._cfg.spreadsheet_id,
            range=f"{tab}!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": rows},
        ).execute()

    def _read_run_rows(self, tab: str, run_id: str) -> tuple[list[list[str]], list[int]]:
        """Return (rows matching run_id, their 1-based row indices in the sheet)."""
        result = (
            self._svc.spreadsheets()
            .values()
            .get(spreadsheetId=self._cfg.spreadsheet_id, range=f"{tab}!A2:Z")
            .execute()
        )
        all_rows = result.get("values", [])
        matched: list[list[str]] = []
        indices: list[int] = []
        for offset, row in enumerate(all_rows):
            # run_id is the last non-empty column we wrote in append_pending; locate by suffix match.
            if run_id and run_id in row:
                matched.append(row)
                indices.append(offset + 2)  # +2 = header row + 1-based
        return matched, indices

    def _delete_rows(self, tab: str, row_indices_1based: list[int]) -> None:
        if not row_indices_1based:
            return
        sheet_id = self._sheet_id_for(tab)
        # Delete from highest to lowest so earlier deletions don't shift indices.
        requests = []
        for idx in sorted(set(row_indices_1based), reverse=True):
            requests.append(
                {
                    "deleteDimension": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": idx - 1,
                            "endIndex": idx,
                        }
                    }
                }
            )
        self._svc.spreadsheets().batchUpdate(
            spreadsheetId=self._cfg.spreadsheet_id, body={"requests": requests}
        ).execute()

    def _sheet_id_for(self, tab: str) -> int:
        meta = (
            self._svc.spreadsheets()
            .get(spreadsheetId=self._cfg.spreadsheet_id)
            .execute()
        )
        for s in meta.get("sheets", []):
            if s["properties"]["title"] == tab:
                return s["properties"]["sheetId"]
        raise RuntimeError(f"Sheet tab not found: {tab}")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
