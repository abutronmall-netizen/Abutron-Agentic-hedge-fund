from __future__ import annotations

import pytest

from app.agents.validation import validate_summary


def test_numeric_validation_accepts_sealed_and_scaled_values():
    evidence = {"sources": [{"excerpt": "Revenue was 54000000000 USD and yield was 4.25."}]}
    validate_summary("Revenue was $54B [1] and the yield was 4.25% [1].", [1], {1}, evidence)


def test_numeric_validation_rejects_fabricated_numbers_and_sources():
    evidence = {"sources": [{"excerpt": "Revenue was 54000000000 USD."}]}
    with pytest.raises(ValueError, match="unsupported numeric"):
        validate_summary("Revenue grew 72% [1].", [1], {1}, evidence)
    with pytest.raises(ValueError, match="outside"):
        validate_summary("Revenue was 54B [9].", [9], {1}, evidence)


def test_evidentiary_summary_requires_citation():
    with pytest.raises(ValueError, match="without a citation"):
        validate_summary("The filing supports a constructive view.", [], {1}, {"sources": []})
    validate_summary("Insufficient evidence: no approved transcript was supplied.", [], set(), {"sources": []})
