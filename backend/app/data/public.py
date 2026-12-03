from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from datetime import datetime, timezone
from statistics import pstdev
from typing import Any

import httpx

from ..config import settings
from .base import ResearchBundle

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


class PublicDataProvider:
    """Read-only SEC, Stooq, and FRED adapter. No credentials are sent to brokers."""

    name = "public"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def _request(self, url: str) -> httpx.Response:
        if "example.invalid" in settings.public_data_user_agent:
            raise RuntimeError("Set PUBLIC_DATA_USER_AGENT to an identifiable application and contact before using public data.")
        headers = {"User-Agent": settings.public_data_user_agent, "Accept": "application/json,text/csv,text/html,*/*"}
        if self._client is not None:
            response = await self._client.get(url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
                response = await client.get(url, headers=headers)
        response.raise_for_status()
        return response

    async def _json(self, url: str) -> Any:
        return (await self._request(url)).json()

    @staticmethod
    def _latest_fact(facts: dict, names: list[str]) -> dict | None:
        us_gaap = facts.get("facts", {}).get("us-gaap", {})
        for name in names:
            concept = us_gaap.get(name)
            if not concept:
                continue
            entries = [entry for unit in concept.get("units", {}).values() for entry in unit]
            eligible = [entry for entry in entries if entry.get("form") in {"10-K", "10-Q"} and entry.get("val") is not None]
            if eligible:
                return max(eligible, key=lambda entry: (entry.get("end", ""), entry.get("filed", "")))
        return None

    @staticmethod
    def _growth(facts: dict, names: list[str]) -> float | None:
        us_gaap = facts.get("facts", {}).get("us-gaap", {})
        for name in names:
            concept = us_gaap.get(name)
            if not concept:
                continue
            entries = [entry for unit in concept.get("units", {}).values() for entry in unit]
            annual = [entry for entry in entries if entry.get("form") == "10-K" and entry.get("fp") == "FY" and entry.get("val")]
            by_end = {entry["end"]: entry["val"] for entry in annual}
            years = sorted(by_end)
            if len(years) >= 2 and by_end[years[-2]]:
                return (by_end[years[-1]] / by_end[years[-2]] - 1) * 100
        return None

    async def get_bundle(self, ticker: str) -> ResearchBundle:
        symbol = ticker.lower()
        ticker_map = await self._json(SEC_TICKERS)
        match = next((row for row in ticker_map.values() if row["ticker"].upper() == ticker), None)
        if not match:
            raise ValueError(f"SEC issuer mapping not found for {ticker}")
        cik = f"{int(match['cik_str']):010d}"
        facts, submissions, prices_response, rates_response = await self._gather(cik, symbol)
        price_rows = list(csv.DictReader(io.StringIO(prices_response.text)))
        valid_prices = [row for row in price_rows if row.get("Close") not in {None, "", "0"}]
        if len(valid_prices) < 30:
            raise RuntimeError("Insufficient point-in-time price history")
        closes = [float(row["Close"]) for row in valid_prices]
        latest_price = closes[-1]
        one_day_change = (closes[-1] / closes[-2] - 1) * 100
        momentum_20 = (closes[-1] / closes[-21] - 1) * 100
        returns = [closes[index] / closes[index - 1] - 1 for index in range(max(1, len(closes) - 60), len(closes))]
        volatility = pstdev(returns) * math.sqrt(252) * 100 if len(returns) > 2 else 0
        revenue = self._latest_fact(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"])
        gross_profit = self._latest_fact(facts, ["GrossProfit"])
        growth = self._growth(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"])
        margin = gross_profit["val"] / revenue["val"] * 100 if gross_profit and revenue and revenue["val"] and gross_profit.get("end") == revenue.get("end") else None
        recent = submissions.get("filings", {}).get("recent", {})
        filing_source = self._filing_metadata(recent, cik)
        filing_excerpt = "No recent filing text was available; company facts remain available."
        if filing_source["url"]:
            try:
                filing_response = await self._request(filing_source["url"])
                plain = _plain_text(filing_response.text)
                filing_excerpt = plain[:1800] if plain else filing_excerpt
            except httpx.HTTPError:
                filing_source["url"] = None
        rate_rows = list(csv.DictReader(io.StringIO(rates_response.text)))
        valid_rates = [row for row in rate_rows if list(row.values())[-1] not in {None, "", "."}]
        latest_rate = valid_rates[-1] if valid_rates else {}
        rate_value = list(latest_rate.values())[-1] if latest_rate else "unavailable"
        price_excerpt = json.dumps({"last_rows": valid_prices[-65:], "calculated": {"momentum_20_pct": momentum_20, "annualized_volatility_pct": volatility}})
        facts_excerpt = json.dumps({"revenue": revenue, "gross_profit": gross_profit, "annual_revenue_growth_pct": growth})
        sources = [
            {"source_key": 1, "title": f"{ticker} · SEC company facts", "source_type": "SEC XBRL", "published_at": revenue.get("filed", "unknown") if revenue else "unknown", "locator": "Point-in-time companyfacts concepts", "excerpt": facts_excerpt, "url": SEC_FACTS.format(cik=cik)},
            {"source_key": 2, "title": f"{ticker} · Latest SEC filing", "source_type": "SEC FILING", "published_at": filing_source["published_at"], "locator": filing_source["locator"], "excerpt": filing_excerpt, "url": filing_source["url"]},
            {"source_key": 3, "title": "FRED · 10-Year Treasury yield", "source_type": "MACRO DATA", "published_at": latest_rate.get("observation_date", latest_rate.get("DATE", "unknown")), "locator": "DGS10 latest observation", "excerpt": f"Latest DGS10 observation: {rate_value}. Source series is point-in-time input; no forward-looking inference is implied.", "url": FRED_SERIES},
            {"source_key": 4, "title": f"{ticker} · Stooq daily history", "source_type": "MARKET DATA", "published_at": valid_prices[-1]["Date"], "locator": "Adjusted daily history · trailing 65 sessions", "excerpt": price_excerpt, "url": STOOQ_HISTORY.format(symbol=symbol)},
        ]
        for source in sources:
            source["content_hash"] = _hash(source["excerpt"])
            source["source_metadata"] = {"simulated": False, "retrieved_at": datetime.now(timezone.utc).isoformat()}
        report = {
            "ticker": ticker, "name": submissions.get("name", match["title"]), "sector": submissions.get("sicDescription", "Public issuer"),
            "price": round(latest_price, 2), "change": round(one_day_change, 2), "stance": "Needs review", "conviction": 50,
            "summary": "A point-in-time public-data bundle has been assembled. Specialist outputs require citation and numeric validation before analyst review; this bundle is not an investment recommendation.",
            "metrics": [
                {"label": "LATEST REVENUE", "value": f"${revenue['val'] / 1e9:.2f}B" if revenue else "N/A", "note": revenue.get("end", "Unavailable") if revenue else "Unavailable"},
                {"label": "ANNUAL GROWTH", "value": f"{growth:+.1f}%" if growth is not None else "N/A", "note": "Latest comparable FY facts"},
                {"label": "GROSS MARGIN", "value": f"{margin:.1f}%" if margin is not None else "N/A", "note": "Matching period only"},
                {"label": "20D MOMENTUM", "value": f"{momentum_20:+.1f}%", "note": f"Volatility {volatility:.1f}% annualized"},
            ],
            "bull": ["No deterministic bull case is inferred; review specialist evidence and source documents."],
            "bear": ["Data coverage, filing comparability, and source revisions require analyst verification."],
            "data_mode": "public",
        }
        snapshot_raw = "".join(source["content_hash"] for source in sources)
        return ResearchBundle(ticker, report, sources, f"public_{_hash(snapshot_raw)[:20]}", datetime.now(timezone.utc).isoformat(), {"simulated": False, "provider": self.name, "cik": cik})

    async def _gather(self, cik: str, symbol: str):
        # Sequential requests keep SEC/FRED usage conservative and simplify retry auditing.
        facts = await self._json(SEC_FACTS.format(cik=cik))
        submissions = await self._json(SEC_SUBMISSIONS.format(cik=cik))
        prices = await self._request(STOOQ_HISTORY.format(symbol=symbol))
        rates = await self._request(FRED_SERIES)
        return facts, submissions, prices, rates

    @staticmethod
    def _filing_metadata(recent: dict, cik: str) -> dict:
        forms = recent.get("form", [])
        for index, form in enumerate(forms):
            if form in {"10-Q", "10-K"}:
                accession = recent["accessionNumber"][index].replace("-", "")
                document = recent["primaryDocument"][index]
                return {"published_at": recent["filingDate"][index], "locator": f"{form} · {document}", "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/{document}"}
        return {"published_at": "unknown", "locator": "No recent 10-K/10-Q", "url": None}
