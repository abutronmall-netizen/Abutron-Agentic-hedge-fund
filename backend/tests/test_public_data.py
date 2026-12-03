from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.data.public import PublicDataProvider
from app.data.quality import validate_bundle


def _json_response(payload) -> httpx.Response:
    return httpx.Response(200, json=payload)


@pytest.mark.asyncio
async def test_public_adapter_builds_hashed_point_in_time_bundle(client):
    prices = "Date,Open,High,Low,Close,Volume\n" + "\n".join(f"{date(2026, 1, 1) + timedelta(days=index)},{index + 1},{index + 2},{index},{index + 1},1000" for index in range(30))
    facts = {
        "facts": {"us-gaap": {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
                {"start": "2024-01-01", "end": "2024-12-31", "filed": "2025-02-01", "form": "10-K", "fp": "FY", "val": 100_000_000_000},
                {"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-02-01", "form": "10-K", "fp": "FY", "val": 120_000_000_000},
            ]}},
            "GrossProfit": {"units": {"USD": [{"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-02-01", "form": "10-K", "fp": "FY", "val": 60_000_000_000}]}},
        }}
    }
    submissions = {
        "name": "NVIDIA Corporation", "sicDescription": "Semiconductors",
        "filings": {"recent": {"form": ["10-K"], "accessionNumber": ["0001-26-000001"], "primaryDocument": ["nvda.htm"], "filingDate": ["2026-02-01"]}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        assert "AbutronTest" in request.headers["user-agent"]
        if "company_tickers" in url:
            return _json_response({"0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA Corporation"}})
        if "companyfacts" in url:
            return _json_response(facts)
        if "submissions" in url:
            return _json_response(submissions)
        if "stooq.com" in url:
            return httpx.Response(200, text=prices)
        if "fred" in url:
            return httpx.Response(200, text="observation_date,DGS10\n2026-12-02,4.25\n")
        if "Archives" in url:
            return httpx.Response(200, text="<html><script>ignore()</script><body>Annual report revenue and risk factors.</body></html>")
        return httpx.Response(404)

    previous = settings.public_data_user_agent
    object.__setattr__(settings, "public_data_user_agent", "AbutronTest test@example.org")
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            bundle = await PublicDataProvider(client).get_bundle("NVDA")
    finally:
        object.__setattr__(settings, "public_data_user_agent", previous)

    assert bundle.snapshot_id.startswith("public_")
    assert bundle.provider_metadata["simulated"] is False
    assert bundle.report["name"] == "NVIDIA Corporation"
    assert bundle.report["metrics"][1]["value"] == "+20.0%"
    assert bundle.report["metrics"][2]["value"] == "50.0%"
    assert len(bundle.sources) == 4
    assert all(len(source["content_hash"]) == 64 for source in bundle.sources)
    assert "risk factors" in bundle.sources[1]["excerpt"]
    assert bundle.sources[2]["published_at"] == "2026-12-02"


@pytest.mark.asyncio
async def test_public_adapter_requires_identifiable_user_agent():
    previous = settings.public_data_user_agent
    object.__setattr__(settings, "public_data_user_agent", "research-contact@example.invalid")
    try:
        with pytest.raises(RuntimeError, match="PUBLIC_DATA_USER_AGENT"):
            await PublicDataProvider().get_bundle("NVDA")
    finally:
        object.__setattr__(settings, "public_data_user_agent", previous)


@pytest.mark.asyncio
async def test_historical_as_of_filters_future_filings_observations_and_revisions(client):
    prices = "Date,Open,High,Low,Close,Volume\n" + "\n".join(f"{date(2025, 1, 1) + timedelta(days=index)},10,11,9,{index + 10},1000" for index in range(40))
    facts = {"facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [
            {"start": "2024-01-01", "end": "2024-12-31", "filed": "2025-02-01", "form": "10-K", "fp": "FY", "val": 100_000_000_000},
            {"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-02-01", "form": "10-K", "fp": "FY", "val": 120_000_000_000},
        ]}},
        "GrossProfit": {"units": {"USD": [{"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-02-01", "form": "10-K", "fp": "FY", "val": 60_000_000_000}]}},
    }}}
    submissions = {"name": "Revision Corp", "filings": {"recent": {"form": ["10-K"], "accessionNumber": ["0001-26-000001"], "primaryDocument": ["future.htm"], "filingDate": ["2026-02-01"]}}}

    def handler(request):
        url = str(request.url)
        if "company_tickers" in url:
            return _json_response({"0": {"cik_str": 1045810, "ticker": "NVDA", "title": "Revision Corp"}})
        if "companyfacts" in url:
            return _json_response(facts)
        if "submissions" in url:
            return _json_response(submissions)
        if "stooq.com" in url:
            return httpx.Response(200, text=prices)
        if "fred" in url:
            return httpx.Response(200, text="observation_date,DGS10\n2025-01-15,4.50\n2025-03-01,4.80\n")
        if "Archives" in url:
            return httpx.Response(200, text="Future filing must not be fetched")
        return httpx.Response(404)

    previous = settings.public_data_user_agent
    object.__setattr__(settings, "public_data_user_agent", "AbutronTest test@example.org")
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            bundle = await PublicDataProvider(http).get_bundle("NVDA", datetime(2025, 2, 15, tzinfo=timezone.utc))
    finally:
        object.__setattr__(settings, "public_data_user_agent", previous)
    validate_bundle(bundle)
    assert bundle.report["metrics"][0]["value"] == "$100.00B"
    assert bundle.report["metrics"][1]["value"] == "N/A"
    assert bundle.report["metrics"][2]["value"] == "N/A"
    assert bundle.sources[1]["source_metadata"]["availability"] == "missing"
    assert bundle.sources[1]["url"] is None
    assert bundle.sources[2]["published_at"] == "2025-01-15"
    assert bundle.sources[3]["published_at"] == "2025-02-09"
    assert bundle.provider_metadata["as_of"].startswith("2025-02-15")
    assert all(source["recorded_at"] is not None for source in bundle.sources)
    assert any("adjustment-vintage" in warning for warning in bundle.report["data_quality_warnings"])
