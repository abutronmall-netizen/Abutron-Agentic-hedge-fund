from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone

from .base import ResearchBundle

DEMO_NOTICE = "Illustrative demo excerpt — not a company disclosure or live market record."

PROFILES = {
    "NVDA": {
        "name": "NVIDIA Corporation", "sector": "Semiconductors · AI infrastructure", "price": 182.44, "change": 1.8,
        "stance": "Constructive", "conviction": 72,
        "summary": "The committee sees continued support from accelerator demand and networking attach, but wants stronger evidence on supply normalization and customer concentration before increasing conviction.",
        "metrics": [{"label": "REVENUE GROWTH", "value": "+62.0%", "note": "Demo YoY estimate"}, {"label": "GROSS MARGIN", "value": "73.4%", "note": "Illustrative period"}, {"label": "FORWARD P/E", "value": "38.2×", "note": "Demo consensus"}, {"label": "FREE CASH FLOW", "value": "$28.4B", "note": "Illustrative TTM"}],
        "bull": ["Systems and networking attach broaden the opportunity beyond standalone accelerators.", "High cash generation provides capacity for continued platform investment."],
        "bear": ["Customer concentration can amplify small changes in capital-expenditure plans.", "A premium multiple leaves the thesis sensitive to supply normalization and margin compression."],
    },
    "MSFT": {
        "name": "Microsoft Corporation", "sector": "Software · Cloud & AI platforms", "price": 512.18, "change": 0.7,
        "stance": "Constructive", "conviction": 68,
        "summary": "Recurring cloud revenue and enterprise distribution support a constructive view, while the committee is watching AI infrastructure returns and the pace of Copilot monetization.",
        "metrics": [{"label": "REVENUE GROWTH", "value": "+17.8%", "note": "Demo YoY estimate"}, {"label": "GROSS MARGIN", "value": "68.9%", "note": "Illustrative period"}, {"label": "FORWARD P/E", "value": "31.6×", "note": "Demo consensus"}, {"label": "FREE CASH FLOW", "value": "$71.2B", "note": "Illustrative TTM"}],
        "bull": ["Enterprise distribution creates a broad adoption path for AI-enabled workflows.", "Recurring revenue and cash generation reduce dependence on a single product cycle."],
        "bear": ["Infrastructure investment may precede monetization and pressure near-term returns.", "Premium valuation requires durable cloud growth and disciplined capital allocation."],
    },
    "AVGO": {
        "name": "Broadcom Inc.", "sector": "Semiconductors · Infrastructure software", "price": 338.62, "change": -0.4,
        "stance": "Needs review", "conviction": 61,
        "summary": "Custom accelerators and networking provide a credible research thread, but agent disagreement is highest around customer concentration, integration execution, and valuation sensitivity.",
        "metrics": [{"label": "REVENUE GROWTH", "value": "+24.1%", "note": "Demo YoY estimate"}, {"label": "GROSS MARGIN", "value": "67.2%", "note": "Illustrative period"}, {"label": "FORWARD P/E", "value": "34.8×", "note": "Demo consensus"}, {"label": "FREE CASH FLOW", "value": "$22.6B", "note": "Illustrative TTM"}],
        "bull": ["Custom silicon and networking expose the thesis to multiple AI infrastructure spending paths.", "Infrastructure software adds a recurring-revenue component to the demo model."],
        "bear": ["A concentrated customer base creates program-timing and negotiating-power risk.", "Integration and leverage assumptions require verification before committee sponsorship."],
    },
}

AGENT_VIEWS = [
    {"role": "fundamental", "display_name": "Fundamental research", "stance": "Constructive", "confidence": 84, "source_ids": [1, 2], "summary": "Cash generation and revenue durability support the thesis; valuation leaves less room for execution misses."},
    {"role": "macro", "display_name": "Macro strategy", "stance": "Neutral", "confidence": 65, "source_ids": [3], "summary": "Restrictive real rates are a valuation headwind, but the sealed demo series shows no systemic liquidity warning."},
    {"role": "technical", "display_name": "Technical analysis", "stance": "Constructive", "confidence": 72, "source_ids": [4], "summary": "The long-run trend is constructive; crowding and short-term breadth prevent a higher-confidence reading."},
    {"role": "sentiment", "display_name": "News & sentiment", "stance": "Cautious", "confidence": 59, "source_ids": [2, 4], "summary": "Tone is favorable while expectations are elevated; the agent flags a risk that optimism is already priced in."},
    {"role": "risk", "display_name": "Risk analysis", "stance": "Conditional", "confidence": 88, "source_ids": [1, 3], "summary": "Further work is conditional on concentration, gap-risk scenarios, and an explicit thesis-invalidation trigger."},
    {"role": "quant", "display_name": "Quant validation", "stance": "Validating", "confidence": 77, "source_ids": [4], "summary": "The evidence supports additional research, not an automatic allocation. Holdout degradation remains within policy."},
]


def _sources(ticker: str) -> list[dict]:
    company = "US rates & liquidity"
    return [
        {"source_key": 1, "title": f"{ticker} · Illustrative quarterly filing", "source_type": "COMPANY FILING", "published_at": "28 Nov 2026", "locator": "Demo MD&A · paragraphs 4–9", "excerpt": f"Operating momentum remained supportive in this simulated filing excerpt. Supply, concentration, and execution assumptions remain explicit analyst verification items. {DEMO_NOTICE}", "url": None},
        {"source_key": 2, "title": f"{ticker} · Simulated earnings call", "source_type": "TRANSCRIPT", "published_at": "27 Nov 2026", "locator": "Demo Q&A · analyst question 3", "excerpt": f"This simulated transcript emphasizes platform demand. Pipeline commentary is not treated as recognized revenue and requires independent corroboration. {DEMO_NOTICE}", "url": None},
        {"source_key": 3, "title": f"{company} · Demo series", "source_type": "MACRO DATA", "published_at": "03 Dec 2026", "locator": "Sealed snapshot · rows 118–126", "excerpt": f"The illustrative rates series shows restrictive but stable financial conditions. Valuation duration is treated as a headwind rather than a standalone directional signal. {DEMO_NOTICE}", "url": None},
        {"source_key": 4, "title": f"{ticker} · Point-in-time market panel", "source_type": "MARKET DATA", "published_at": "03 Dec 2026", "locator": "Demo daily series · 252 sessions", "excerpt": f"The simulated price panel remains above its long-run baseline with positive medium-term momentum. Crowding and gap sensitivity are elevated relative to the demo universe. {DEMO_NOTICE}", "url": None},
    ]


class FixtureDataProvider:
    name = "fixture"

    async def get_bundle(self, ticker: str, as_of=None) -> ResearchBundle:
        if as_of is not None:
            raise ValueError("Illustrative fixtures do not support historical as-of research; use the public provider")
        if ticker not in PROFILES:
            raise ValueError(f"No fixture research bundle is available for {ticker}. Choose NVDA, MSFT, or AVGO.")
        report = copy.deepcopy(PROFILES[ticker])
        report["ticker"] = ticker
        report["data_mode"] = "simulated"
        sources = _sources(ticker)
        snapshot = hashlib.sha256(json.dumps({"report": report, "sources": sources}, sort_keys=True).encode()).hexdigest()[:20]
        for source in sources:
            source["content_hash"] = hashlib.sha256(source["excerpt"].encode()).hexdigest()
            source["source_metadata"] = {"simulated": True, "entitlement": "alpha-lab"}
        return ResearchBundle(
            ticker=ticker,
            report=report,
            sources=sources,
            snapshot_id=f"fixture_{snapshot}",
            point_in_time=datetime.now(timezone.utc).isoformat(),
            provider_metadata={"simulated": True, "provider": self.name},
        )
