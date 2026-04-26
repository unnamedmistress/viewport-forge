import io

import openpyxl
import pytest

from order_automation.gmail_client import EmailAttachment
from order_automation.parser import parse_attachment


def _xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_csv_parsing_drops_empty_rows():
    csv_bytes = b"customer,sku,qty\nAlice,WIDGET-1,2\n\nBob,WIDGET-2,5\n"
    att = EmailAttachment(filename="orders.csv", mime_type="text/csv", data=csv_bytes)
    parsed = parse_attachment(att)
    assert len(parsed.sheets) == 1
    assert parsed.sheets[0].rows == [
        ["customer", "sku", "qty"],
        ["Alice", "WIDGET-1", "2"],
        ["Bob", "WIDGET-2", "5"],
    ]


def test_xlsx_parsing_preserves_order_and_drops_blank_rows():
    data = _xlsx_bytes(
        [
            ["Order Date", "Cust", "SKU", "Qty"],
            ["2026-04-27", "Alice", "WIDGET-1", 2],
            [None, None, None, None],
            ["2026-04-27", "Bob", "WIDGET-2", 5.0],
        ]
    )
    att = EmailAttachment(
        filename="orders.xlsx",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        data=data,
    )
    parsed = parse_attachment(att)
    rows = parsed.sheets[0].rows
    assert rows[0] == ["Order Date", "Cust", "SKU", "Qty"]
    # Float-with-integer-value coerced to int string.
    assert rows[2] == ["2026-04-27", "Bob", "WIDGET-2", "5"]
    assert len(rows) == 3  # blank row dropped


def test_unsupported_mime_raises():
    att = EmailAttachment(filename="orders.pdf", mime_type="application/pdf", data=b"%PDF-1.4")
    with pytest.raises(ValueError, match="Unsupported"):
        parse_attachment(att)
