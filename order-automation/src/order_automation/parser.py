"""Parse raw spreadsheet attachments into a uniform list-of-rows the LLM can map.

Schema-agnostic by design: we deliberately do NOT try to identify columns. Every cell
on every sheet is sent to the LLM as raw text, and Claude is responsible for figuring
out which columns mean what. This is the whole reason this automation exists — the
upstream schema varies week-to-week.
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass

from openpyxl import load_workbook

from .gmail_client import EmailAttachment

log = logging.getLogger(__name__)

XLSX_MIME = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}
CSV_MIME = {"text/csv", "application/csv", "text/plain"}


@dataclass
class ParsedSheet:
    sheet_name: str
    rows: list[list[str]]  # Each row is a list of cell strings; ragged rows allowed.


@dataclass
class ParsedAttachment:
    filename: str
    sha256: str
    sheets: list[ParsedSheet]

    @property
    def total_cells(self) -> int:
        return sum(sum(len(r) for r in s.rows) for s in self.sheets)


def parse_attachment(att: EmailAttachment) -> ParsedAttachment:
    """Parse XLSX or CSV into a uniform list-of-rows. Raises ValueError on unsupported types."""
    if att.mime_type in XLSX_MIME or att.filename.lower().endswith((".xlsx", ".xlsm")):
        sheets = _parse_xlsx(att.data)
    elif att.mime_type in CSV_MIME or att.filename.lower().endswith((".csv", ".tsv")):
        sheets = _parse_csv(att.data, att.filename)
    else:
        raise ValueError(
            f"Unsupported attachment: filename={att.filename} mime={att.mime_type}. "
            "V1 supports XLSX and CSV only."
        )
    return ParsedAttachment(filename=att.filename, sha256=att.sha256, sheets=sheets)


def _parse_xlsx(data: bytes) -> list[ParsedSheet]:
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out: list[ParsedSheet] = []
    for ws in wb.worksheets:
        rows: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            cells = [_cell_to_str(c) for c in row]
            # Drop fully-empty rows, but preserve trailing empties within a non-empty row
            # (the LLM may use position information).
            if any(c for c in cells):
                rows.append(cells)
        if rows:
            out.append(ParsedSheet(sheet_name=ws.title, rows=rows))
    if not out:
        raise ValueError("XLSX contained no non-empty rows.")
    return out


def _parse_csv(data: bytes, filename: str) -> list[ParsedSheet]:
    text = data.decode("utf-8-sig", errors="replace")
    delimiter = "\t" if filename.lower().endswith(".tsv") else _sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [[(c or "").strip() for c in row] for row in reader if any((c or "").strip() for c in row)]
    if not rows:
        raise ValueError("CSV contained no non-empty rows.")
    return [ParsedSheet(sheet_name=filename, rows=rows)]


def _sniff_delimiter(text: str) -> str:
    sample = text[:4096]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def _cell_to_str(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()
