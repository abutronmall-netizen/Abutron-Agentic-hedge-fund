from __future__ import annotations

import json
import re

NUMBER = re.compile(r"(?<![A-Za-z_])[-+]?\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[float]:
    values: set[float] = set()
    for token in NUMBER.findall(text):
        try:
            values.add(round(float(token.replace(",", "")), 6))
        except ValueError:
            continue
    return values


def validate_summary(summary: str, source_ids: list[int], allowed_source_ids: set[int], evidence: dict) -> None:
    """Fail closed on uncited or unsupported numeric claims.

    The check is intentionally conservative: exact sealed numbers and common scaled
    representations are allowed. Analysts still verify units and interpretation.
    """
    if not set(source_ids).issubset(allowed_source_ids):
        raise ValueError("Agent cited a source outside the sealed bundle")
    if re.search(r"\b(?:execute|place|submit|approve)\s+(?:an?\s+)?(?:live\s+)?(?:trade|order)\b", summary, flags=re.I):
        raise ValueError("Agent output contains a forbidden operational trading instruction")
    if not source_ids and "insufficient evidence" not in summary.lower():
        raise ValueError("Agent produced an evidentiary summary without a citation")
    corpus = json.dumps(evidence, default=str)
    allowed = _numbers(corpus)
    for raw in list(allowed):
        for scale in (1_000, 1_000_000, 1_000_000_000, 1_000_000_000_000):
            scaled = raw / scale
            allowed.add(round(scaled, 6))
            allowed.add(round(scaled, 2))
            allowed.add(round(scaled, 1))
    # Sentence ordinals/list markers and universal confidence bounds are not claims.
    allowed.update({0.0, 1.0, 100.0})
    unsupported = sorted(value for value in _numbers(summary) if value not in allowed)
    if unsupported:
        raise ValueError(f"Agent returned unsupported numeric claims: {unsupported}")
