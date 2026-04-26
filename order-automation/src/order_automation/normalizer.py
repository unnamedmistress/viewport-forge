"""Claude-driven normalization: raw rows + target schema -> mapped rows + per-row confidence.

The LLM call is the only place where schema interpretation happens. We give Claude:
- The full target schema (with type + description per field).
- The complete parsed attachment (every sheet, every row, original positions preserved).
- Strict output format: a JSON array of objects, one per detected order row.

Output contract enforced by parsing + validation here. If the model returns malformed
JSON or fails the contract, we raise — the run fails loudly so the operator knows to
look at the audit log instead of silently writing garbage to the Sheet.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import anthropic
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import ClaudeConfig, ConfidenceConfig, SchemaField
from .parser import ParsedAttachment

log = logging.getLogger(__name__)


@dataclass
class NormalizedRow:
    values: dict[str, Any]
    confidence: float
    reasoning: str
    flags: list[str]
    source_locator: str  # e.g. "Sheet1!A4" or "row 5" — for audit traceability

    @property
    def confidence_band(self) -> str:
        return _band_for(self.confidence)


@dataclass
class NormalizationResult:
    rows: list[NormalizedRow]
    high: list[NormalizedRow]
    medium: list[NormalizedRow]
    low: list[NormalizedRow]
    raw_response: str
    input_tokens: int
    output_tokens: int


def _band_for(conf: float, *, hi: float = 0.85, med: float = 0.60) -> str:
    if conf >= hi:
        return "high"
    if conf >= med:
        return "medium"
    return "low"


SYSTEM_PROMPT = """\
You are a data-normalization service for a small business's weekly orders intake.
You receive raw spreadsheet rows (any layout) and a target schema, and you must map
each detected order row into the schema. The source schema varies week to week:
column names may differ, header rows may be missing, metadata rows may appear above
or below the data, and quantity/date formats are inconsistent.

For each detected order row, output one JSON object with:
- "values": an object whose keys are EXACTLY the target schema field names. Coerce
  values to the declared types. For dates, use ISO 8601 (YYYY-MM-DD). For integers,
  parse strings like "2 ea" or "two" to 2. Use empty string for missing strings,
  null for missing dates/integers.
- "confidence": a float in [0,1]. Be honest. Reserve >=0.85 only when you are sure
  about EVERY field. Use 0.60-0.84 when most fields are clear but at least one
  required interpretation involved guessing. Use <0.60 when the row is ambiguous,
  partial, or you suspect it isn't an order row at all.
- "reasoning": one short sentence. Why this confidence? What ambiguity, if any?
- "flags": array of short strings, e.g. ["missing_ship_date", "unit_assumed_each",
  "qty_inferred_from_text"]. Empty array if everything was unambiguous.
- "source_locator": a human-readable pointer back to the source row, e.g.
  "Sheet1!row 3" or "orders.csv:row 7". Use the sheet/file names provided.

Skip rows that are clearly headers, totals, blank separators, or instructions to
the operator. Do NOT invent orders. If the entire attachment contains zero plausible
order rows, return an empty array.

Output JSON ONLY — a single top-level JSON array. No prose, no markdown fences.\
"""


def _build_user_message(schema: list[SchemaField], parsed: ParsedAttachment) -> str:
    schema_lines = "\n".join(
        f"- {f.name} ({f.type}): {f.description}" for f in schema
    )
    sheet_blocks: list[str] = []
    for sheet in parsed.sheets:
        body = "\n".join(
            f"  row {i + 1}: " + " | ".join(c for c in row)
            for i, row in enumerate(sheet.rows)
        )
        sheet_blocks.append(f"### Sheet: {sheet.sheet_name}\n{body}")
    return (
        f"Source filename: {parsed.filename}\n\n"
        f"Target schema:\n{schema_lines}\n\n"
        f"Raw rows:\n" + "\n\n".join(sheet_blocks)
    )


class Normalizer:
    def __init__(
        self,
        api_key: str,
        claude_config: ClaudeConfig,
        confidence_config: ConfidenceConfig,
        schema: list[SchemaField],
    ):
        self._client = anthropic.Anthropic(api_key=api_key)
        self._claude = claude_config
        self._confidence = confidence_config
        self._schema = schema

    def normalize(self, parsed: ParsedAttachment) -> NormalizationResult:
        user_message = _build_user_message(self._schema, parsed)
        # Cheap upper-bound token check before paying for the call.
        approx_tokens = len(user_message) // 3 + len(SYSTEM_PROMPT) // 3
        if approx_tokens > self._confidence.max_tokens_per_run:
            raise RuntimeError(
                f"Projected input tokens {approx_tokens} exceed cap "
                f"{self._confidence.max_tokens_per_run}. Refusing to call API."
            )
        response = self._call(user_message)
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        rows = _parse_response(text, [f.name for f in self._schema])
        result = NormalizationResult(
            rows=rows,
            high=[r for r in rows if r.confidence >= self._confidence.high_threshold],
            medium=[
                r
                for r in rows
                if self._confidence.medium_threshold
                <= r.confidence
                < self._confidence.high_threshold
            ],
            low=[r for r in rows if r.confidence < self._confidence.medium_threshold],
            raw_response=text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )
        return result

    @retry(
        retry=retry_if_exception_type(
            (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.APIStatusError)
        ),
        wait=wait_exponential(multiplier=5, min=5, max=120),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    def _call(self, user_message: str) -> anthropic.types.Message:
        return self._client.messages.create(
            model=self._claude.model,
            max_tokens=self._claude.max_tokens,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
        )


def _parse_response(text: str, schema_names: list[str]) -> list[NormalizedRow]:
    text = text.strip()
    # Tolerate accidental fenced output even though the prompt forbids it.
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].lstrip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Claude response was not valid JSON: {e}\n--- raw ---\n{text[:2000]}")
    if not isinstance(data, list):
        raise ValueError(f"Claude response was not a JSON array: {type(data).__name__}")
    out: list[NormalizedRow] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError(f"Row {i} is not an object: {item!r}")
        try:
            values = item["values"]
            confidence = float(item["confidence"])
            reasoning = str(item.get("reasoning", ""))
            flags = list(item.get("flags", []) or [])
            source_locator = str(item.get("source_locator", f"row {i + 1}"))
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"Row {i} missing required field: {e}")
        if not isinstance(values, dict):
            raise ValueError(f"Row {i} 'values' is not an object")
        # Fill missing schema keys with empty strings rather than failing — the LLM
        # is expected to omit fields it couldn't determine, and downstream code
        # expects every schema column to exist for the Sheet write.
        for name in schema_names:
            values.setdefault(name, "")
        out.append(
            NormalizedRow(
                values=values,
                confidence=max(0.0, min(1.0, confidence)),
                reasoning=reasoning,
                flags=flags,
                source_locator=source_locator,
            )
        )
    return out
