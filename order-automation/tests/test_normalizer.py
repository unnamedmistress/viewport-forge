import json

import pytest

from order_automation.normalizer import _parse_response


SCHEMA = ["order_date", "customer_name", "customer_email", "sku", "quantity", "ship_date", "notes"]


def test_parse_valid_response():
    data = json.dumps(
        [
            {
                "values": {
                    "order_date": "2026-04-27",
                    "customer_name": "Alice",
                    "sku": "WIDGET-1",
                    "quantity": 2,
                },
                "confidence": 0.93,
                "reasoning": "All fields explicit in source.",
                "flags": [],
                "source_locator": "Sheet1!row 2",
            }
        ]
    )
    rows = _parse_response(data, SCHEMA)
    assert len(rows) == 1
    r = rows[0]
    assert r.confidence == 0.93
    # Missing schema fields are filled with empty strings.
    assert r.values["customer_email"] == ""
    assert r.values["ship_date"] == ""


def test_parse_strips_markdown_fence():
    raw = "```json\n[{\"values\":{},\"confidence\":0.5}]\n```"
    rows = _parse_response(raw, SCHEMA)
    assert len(rows) == 1
    assert rows[0].confidence == 0.5


def test_parse_clamps_confidence():
    raw = json.dumps([{"values": {}, "confidence": 1.5}, {"values": {}, "confidence": -0.2}])
    rows = _parse_response(raw, SCHEMA)
    assert rows[0].confidence == 1.0
    assert rows[1].confidence == 0.0


def test_parse_rejects_non_array():
    with pytest.raises(ValueError, match="not a JSON array"):
        _parse_response("{}", SCHEMA)


def test_parse_rejects_missing_values():
    with pytest.raises(ValueError, match="missing required field"):
        _parse_response('[{"confidence":0.9}]', SCHEMA)


def test_parse_rejects_invalid_json():
    with pytest.raises(ValueError, match="not valid JSON"):
        _parse_response("totally not json", SCHEMA)
