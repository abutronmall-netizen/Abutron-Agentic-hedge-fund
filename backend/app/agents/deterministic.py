from __future__ import annotations

from ..data.base import ResearchBundle
from ..data.fixture import AGENT_VIEWS
from .base import AgentResult


class DeterministicAgentProvider:
    """Offline reference provider. It is deliberately not presented as an LLM."""

    name = "deterministic"
    model_name = "deterministic-research-v1"

    async def analyze(self, role: str, display_name: str, bundle: ResearchBundle) -> AgentResult:
        view = next((item for item in AGENT_VIEWS if item["role"] == role), None)
        if view is None:
            raise ValueError(f"Unknown agent role: {role}")
        if bundle.provider_metadata.get("simulated", True):
            return AgentResult(stance=view["stance"], confidence=view["confidence"], summary=view["summary"], source_ids=view["source_ids"], model=self.model_name, tool_trace=[{"tool": "sealed_fixture_bundle", "snapshot": bundle.snapshot_id, "write_access": False}])
        source_ids = [1, 2] if role == "fundamental" else [3] if role == "macro" else [4] if role in {"technical", "quant"} else [1, 3]
        if role == "sentiment":
            return AgentResult("Insufficient evidence", 0, "No approved news or transcript source is present in this public-data bundle. No sentiment conclusion was generated.", [], self.model_name, tool_trace=[{"tool": "coverage_check", "result": "news_unavailable"}])
        summaries = {
            "fundamental": "SEC company facts and the latest filing were sealed for review. Compare reporting periods and verify every extracted figure before forming a thesis.",
            "macro": "The FRED rate observation is an input, not a directional forecast. Duration sensitivity requires scenario analysis.",
            "technical": "Price momentum and realized volatility were calculated from the sealed daily series. Corporate actions and data revisions remain verification items.",
            "risk": "Public-data coverage and market-gap scenarios require analyst review. No portfolio action is recommended by this deterministic provider.",
            "quant": "No strategy backtest was performed in this research run. Price statistics alone do not establish an investable signal.",
        }
        stance = "Needs review" if role in {"fundamental", "risk", "quant"} else "Neutral"
        return AgentResult(stance, 50, summaries.get(role, summaries["risk"]), source_ids, self.model_name, tool_trace=[{"tool": "public_data_bundle", "snapshot": bundle.snapshot_id, "write_access": False}])
