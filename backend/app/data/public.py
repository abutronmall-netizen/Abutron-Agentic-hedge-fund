from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from datetime import date, datetime, time, timezone
from statistics import pstdev
from typing import Any

import httpx

from ..config import settings
from .base import ResearchBundle
from .http import request_with_cache

SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
STOOQ_HISTORY = "https://stooq.com/q/d/l/?s={symbol}.us&i=d"
FRED_SERIES = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _plain_text(html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _date_value(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None


def _valid_time(value: str | None) -> datetime | None:
    parsed = _date_value(value)
    return datetime.combine(parsed, time.min, tzinfo=timezone.utc) if parsed else None


def _filed_on_or_before(entry: dict, as_of: datetime | None) -> bool:
    filed = _date_value(entry.get("filed"))
    return as_of is None or (filed is not None and filed <= as_of.date())


class PublicDataProvider:
    """Read-only SEC, Stooq, and FRED adapter with persistent HTTP caching."""

    name = "public"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._cache_status: dict[str, str] = {}

    @staticmethod
    def corporate_action_disclosure() -> dict:
        return {"policy": "Current Stooq vendor adjustments only; no independent corporate-action ledger", "limitation": "Current-adjusted prices do not reconstruct the historical adjustment-vintage archive for splits, dividends, or vendor revisions."}

    async def _request(self, url: str) -> httpx.Response:
        if "example.invalid" in settings.public_data_user_agent:
            raise RuntimeError("Set PUBLIC_DATA_USER_AGENT to an identifiable application and contact before using public data.")
        headers = {"User-Agent": settings.public_data_user_agent, "Accept": "application/json,text/csv,text/html,*/*"}
        response = await request_with_cache(self._client, url, headers)
        self._cache_status[url] = response.headers.get("X-Abutron-Cache", "miss")
        return response

    async def _json(self, url: str) -> Any:
        return (await self._request(url)).json()

    @staticmethod
    def _latest_fact(facts: dict, names: list[str], as_of: datetime | None = None) -> dict | None:
        us_gaap = facts.get("facts", {}).get("us-gaap", {})
        for name in names:
            concept = us_gaap.get(name)
            if not concept:
                continue
            entries = [entry for unit in concept.get("units", {}).values() for entry in unit]
            eligible = [entry for entry in entries if entry.get("form") in {"10-K", "10-Q"} and entry.get("val") is not None and _filed_on_or_before(entry, as_of)]
            if eligible:
                selected = max(eligible, key=lambda entry: (entry.get("end", ""), entry.get("filed", ""), entry.get("accn", "")))
                return {**selected, "concept": name, "revision_count": len([entry for entry in eligible if entry.get("end") == selected.get("end")])}
        return None

    @staticmethod
    def _growth(facts: dict, names: list[str], as_of: datetime | None = None) -> float | None:
        us_gaap = facts.get("facts", {}).get("us-gaap", {})
        for name in names:
            concept = us_gaap.get(name)
            if not concept:
                continue
            entries = [entry for unit in concept.get("units", {}).values() for entry in unit]
            annual = []
            for entry in entries:
                start, end = _date_value(entry.get("start")), _date_value(entry.get("end"))
                if entry.get("form") == "10-K" and entry.get("fp") == "FY" and entry.get("val") is not None and start and end and 300 <= (end - start).days <= 450 and _filed_on_or_before(entry, as_of):
                    annual.append(entry)
            by_end: dict[str, dict] = {}
            for entry in sorted(annual, key=lambda item: (item.get("filed", ""), item.get("accn", ""))):
                by_end[entry["end"]] = entry
            years = sorted(by_end)
            if len(years) >= 2 and by_end[years[-2]]["val"]:
                return (by_end[years[-1]]["val"] / by_end[years[-2]]["val"] - 1) * 100
        return None

    async def get_bundle(self, ticker: str, as_of: datetime | None = None) -> ResearchBundle:
        symbol = ticker.lower()
        ticker_map = await self._json(SEC_TICKERS)
        match = next((row for row in ticker_map.values() if row["ticker"].upper() == ticker), None)
        if not match:
            raise ValueError(f"SEC issuer mapping not found for {ticker}")
        cik = f"{int(match['cik_str']):010d}"
        facts, submissions, prices_response, rates_response = await self._gather(cik, symbol)
        cutoff = as_of.date() if as_of else None
        price_rows = list(csv.DictReader(io.StringIO(prices_response.text)))
        valid_prices = [row for row in price_rows if row.get("Close") not in {None, "", "0"} and (cutoff is None or (_date_value(row.get("Date")) or date.max) <= cutoff)]
        if len(valid_prices) < 30:
            raise RuntimeError("Insufficient point-in-time price history at the requested as-of date")
        closes = [float(row["Close"]) for row in valid_prices]
        latest_price = closes[-1]
        one_day_change = (closes[-1] / closes[-2] - 1) * 100
        momentum_20 = (closes[-1] / closes[-21] - 1) * 100
        returns = [closes[index] / closes[index - 1] - 1 for index in range(max(1, len(closes) - 60), len(closes))]
        volatility = pstdev(returns) * math.sqrt(252) * 100 if len(returns) > 2 else 0
        revenue = self._latest_fact(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"], as_of)
        gross_profit = self._latest_fact(facts, ["GrossProfit"], as_of)
        growth = self._growth(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"], as_of)
        same_period = bool(gross_profit and revenue and gross_profit.get("end") == revenue.get("end") and gross_profit.get("start") == revenue.get("start") and gross_profit.get("form") == revenue.get("form"))
        margin = gross_profit["val"] / revenue["val"] * 100 if same_period and revenue["val"] else None
        recent = submissions.get("filings", {}).get("recent", {})
        filing_source = self._filing_metadata(recent, cik, as_of)
        filing_excerpt = "No eligible filing text was available at the evidence cutoff; company facts remain available."
        filing_status = "missing"
        if filing_source["url"]:
            try:
                filing_response = await self._request(filing_source["url"])
                plain = _plain_text(filing_response.text)
                filing_excerpt = plain[:1800] if plain else filing_excerpt
                filing_status = "available" if plain else "missing"
                filing_source["cache"] = filing_response.headers.get("X-Abutron-Cache", "miss")
            except (httpx.HTTPError, RuntimeError) as error:
                filing_source["url"] = None
                filing_source["error"] = str(error)[:500]
        rate_rows = list(csv.DictReader(io.StringIO(rates_response.text)))
        valid_rates = [row for row in rate_rows if list(row.values())[-1] not in {None, "", "."} and (cutoff is None or (_date_value(row.get("observation_date", row.get("DATE"))) or date.max) <= cutoff)]
        latest_rate = valid_rates[-1] if valid_rates else {}
        rate_value = list(latest_rate.values())[-1] if latest_rate else "unavailable"
        price_excerpt = json.dumps({"last_rows": valid_prices[-65:], "calculated": {"momentum_20_pct": momentum_20, "annualized_volatility_pct": volatility}, "adjustment_basis": "Stooq current vendor-adjusted history"})
        facts_excerpt = json.dumps({"revenue": revenue, "gross_profit": gross_profit, "annual_revenue_growth_pct": growth, "selection_cutoff": cutoff.isoformat() if cutoff else None})
        recorded_at = datetime.now(timezone.utc)
        sources = [
            {"source_key": 1, "title": f"{ticker} · SEC company facts", "source_type": "SEC XBRL", "published_at": revenue.get("filed", "unknown") if revenue else "unknown", "valid_time": _valid_time(revenue.get("end")) if revenue else None, "locator": "Filed-date-filtered companyfacts concepts", "excerpt": facts_excerpt, "url": SEC_FACTS.format(cik=cik)},
            {"source_key": 2, "title": f"{ticker} · Latest eligible SEC filing", "source_type": "SEC FILING", "published_at": filing_source["published_at"], "valid_time": _valid_time(filing_source["published_at"]), "locator": filing_source["locator"], "excerpt": filing_excerpt, "url": filing_source["url"]},
            {"source_key": 3, "title": "FRED · 10-Year Treasury yield", "source_type": "MACRO DATA", "published_at": latest_rate.get("observation_date", latest_rate.get("DATE", "unknown")), "valid_time": _valid_time(latest_rate.get("observation_date", latest_rate.get("DATE"))), "locator": "DGS10 latest eligible observation", "excerpt": f"Latest eligible DGS10 observation: {rate_value}. No forward-looking inference is implied.", "url": FRED_SERIES},
            {"source_key": 4, "title": f"{ticker} · Stooq daily history", "source_type": "MARKET DATA", "published_at": valid_prices[-1]["Date"], "valid_time": _valid_time(valid_prices[-1]["Date"]), "locator": "Current vendor-adjusted daily history · trailing 65 eligible sessions", "excerpt": price_excerpt, "url": STOOQ_HISTORY.format(symbol=symbol)},
        ]
        for source in sources:
            response = prices_response if source["source_key"] == 4 else rates_response if source["source_key"] == 3 else None
            cache_status = response.headers.get("X-Abutron-Cache", "miss") if response else filing_source.get("cache", "miss") if source["source_key"] == 2 else self._cache_status.get(SEC_FACTS.format(cik=cik), "miss")
            source.update({
                "recorded_at": recorded_at,
                "content_hash": _hash(source["excerpt"]),
                "source_metadata": {"simulated": False, "retrieved_at": recorded_at.isoformat(), "as_of": as_of.isoformat() if as_of else None, "cache": cache_status, "stale": cache_status == "stale-if-error", "untrusted_content": True, "instruction_handling": "Evidence only; embedded commands are ignored", "availability": filing_status if source["source_key"] == 2 else "available"},
            })
        stale_sources = [source["source_key"] for source in sources if source["source_metadata"]["stale"]]
        warnings = ["Stooq adjustments are the vendor's current series, not a historical adjustment-vintage archive; splits, dividends, and later vendor revisions require independent verification."]
        if as_of:
            warnings.append("The as-of filter uses filing/observation dates on currently retrieved vendor data; it cannot prove what a vendor displayed at that historical instant.")
        if stale_sources:
            warnings.append(f"Stale-if-error cache used for sources {stale_sources}; results are labeled and require refresh before reliance.")
        if filing_status != "available":
            warnings.append("Eligible filing text is missing; filing-derived claims must not be inferred.")
        report = {
            "ticker": ticker, "name": submissions.get("name", match["title"]), "sector": submissions.get("sicDescription", "Public issuer"),
            "price": round(latest_price, 2), "change": round(one_day_change, 2), "stance": "Needs review", "conviction": 50,
            "summary": "A date-filtered public-data bundle has been assembled. Specialist outputs require citation and numeric validation before analyst review; this bundle is not an investment recommendation.",
            "metrics": [
                {"label": "LATEST REVENUE", "value": f"${revenue['val'] / 1e9:.2f}B" if revenue else "N/A", "note": f"{revenue.get('start', '?')} to {revenue.get('end', '?')} · filed {revenue.get('filed', '?')}" if revenue else "Unavailable at cutoff"},
                {"label": "ANNUAL GROWTH", "value": f"{growth:+.1f}%" if growth is not None else "N/A", "note": "Comparable 300–450 day FY facts; latest eligible revisions"},
                {"label": "GROSS MARGIN", "value": f"{margin:.1f}%" if margin is not None else "N/A", "note": "Matching start, end, and form only"},
                {"label": "20D MOMENTUM", "value": f"{momentum_20:+.1f}%", "note": f"Volatility {volatility:.1f}% annualized · current vendor adjustments"},
            ],
            "bull": ["No deterministic bull case is inferred; review specialist evidence and source documents."],
            "bear": ["Data coverage, filing comparability, corporate actions, and source revisions require analyst verification."],
            "data_mode": "public-stale" if stale_sources else "public", "data_quality_warnings": warnings,
            "bitemporal": {"valid_time": "Observation or fiscal-period end", "recorded_time": recorded_at.isoformat(), "as_of": as_of.isoformat() if as_of else None},
        }
        snapshot_raw = "".join(source["content_hash"] for source in sources) + (as_of.isoformat() if as_of else "")
        provider_metadata = {"simulated": False, "provider": self.name, "cik": cik, "as_of": as_of.isoformat() if as_of else None, "stale_sources": stale_sources, "cache": {"prices": prices_response.headers.get("X-Abutron-Cache", "miss"), "rates": rates_response.headers.get("X-Abutron-Cache", "miss")}, "corporate_action_policy": self.corporate_action_disclosure()["policy"], "vendor_revision_policy": "Latest SEC fact filed on/before cutoff; historical vendor display state is not reconstructed", "warnings": warnings}
        return ResearchBundle(ticker, report, sources, f"public_{_hash(snapshot_raw)[:20]}", as_of.isoformat() if as_of else recorded_at.isoformat(), provider_metadata)

    async def _gather(self, cik: str, symbol: str):
        facts_response = await self._request(SEC_FACTS.format(cik=cik))
        submissions = await self._json(SEC_SUBMISSIONS.format(cik=cik))
        prices = await self._request(STOOQ_HISTORY.format(symbol=symbol))
        rates = await self._request(FRED_SERIES)
        facts_response.headers["X-Abutron-Cache"] = facts_response.headers.get("X-Abutron-Cache", "miss")
        return facts_response.json(), submissions, prices, rates

    @staticmethod
    def _filing_metadata(recent: dict, cik: str, as_of: datetime | None = None) -> dict:
        forms = recent.get("form", [])
        for index, form in enumerate(forms):
            filing_date = recent.get("filingDate", [""] * len(forms))[index]
            if form in {"10-Q", "10-K"} and (as_of is None or (_date_value(filing_date) or date.max) <= as_of.date()):
                accession = recent["accessionNumber"][index].replace("-", "")
                document = recent["primaryDocument"][index]
                return {"published_at": filing_date, "locator": f"{form} · {document}", "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/{document}"}
        return {"published_at": "unknown", "locator": "No eligible 10-K/10-Q at cutoff", "url": None}
