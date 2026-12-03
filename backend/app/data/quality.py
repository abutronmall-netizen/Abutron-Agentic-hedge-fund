from __future__ import annotations

import hashlib
import json

from .base import ResearchBundle


def _metric(bundle: ResearchBundle, label: str) -> str | None:
    return next((str(item.get("value")) for item in bundle.report.get("metrics", []) if item.get("label") == label), None)


def validate_bundle(bundle: ResearchBundle) -> None:
    keys = [source.get("source_key") for source in bundle.sources]
    if len(keys) != len(set(keys)):
        raise ValueError("Evidence bundle contains duplicate source keys")
    for source in bundle.sources:
        if hashlib.sha256(str(source.get("excerpt", "")).encode()).hexdigest() != source.get("content_hash"):
            raise ValueError(f"Evidence hash mismatch for source {source.get('source_key')}")
    if not str(bundle.report.get("data_mode", "")).startswith("public"):
        return
    by_key = {source["source_key"]: source for source in bundle.sources}
    try:
        market = json.loads(by_key[4]["excerpt"])
        source_price = round(float(market["last_rows"][-1]["Close"]), 2)
        if abs(source_price - float(bundle.report["price"])) > 0.011:
            raise ValueError(f"Contradictory market evidence: report {bundle.report['price']} vs source {source_price}")
        facts = json.loads(by_key[1]["excerpt"])
        revenue = facts.get("revenue")
        displayed_revenue = _metric(bundle, "LATEST REVENUE")
        if revenue and displayed_revenue and displayed_revenue != "N/A":
            expected = f"${revenue['val'] / 1e9:.2f}B"
            if displayed_revenue != expected:
                raise ValueError(f"Contradictory revenue evidence: report {displayed_revenue} vs source {expected}")
        displayed_growth = _metric(bundle, "ANNUAL GROWTH")
        growth = facts.get("annual_revenue_growth_pct")
        if growth is not None and displayed_growth and displayed_growth != "N/A" and displayed_growth != f"{growth:+.1f}%":
            raise ValueError("Contradictory annual-growth evidence between report and source")
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise ValueError(f"Malformed structured evidence: {error}") from error
