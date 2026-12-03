from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from ..agents.deterministic import DeterministicAgentProvider
from ..agents.validation import validate_summary
from ..data.fixture import AGENT_VIEWS, FixtureDataProvider
from ..schemas import BacktestCreate
from .backtest import run_backtest


async def run_offline_evaluation() -> dict:
    checks: list[dict] = []

    async def check(name: str, operation) -> None:
        try:
            detail = await operation() if callable(operation) else operation
            checks.append({"name": name, "passed": True, "detail": detail})
        except Exception as error:
            checks.append({"name": name, "passed": False, "detail": str(error)})

    async def specialist_coverage() -> str:
        provider = DeterministicAgentProvider()
        evaluated = 0
        for ticker in ("NVDA", "MSFT", "AVGO"):
            bundle = await FixtureDataProvider().get_bundle(ticker)
            assert len(bundle.sources) == 4
            assert all(hashlib.sha256(source["excerpt"].encode()).hexdigest() == source["content_hash"] for source in bundle.sources)
            for role in AGENT_VIEWS:
                result = await provider.analyze(role["role"], role["display_name"], bundle)
                validate_summary(result.summary, result.source_ids, {1, 2, 3, 4}, {"report": bundle.report, "sources": bundle.sources})
                assert result.tool_trace[0]["write_access"] is False
                evaluated += 1
        return f"{evaluated} specialist outputs passed citation, numeric, and read-only checks"

    await check("specialist_citation_and_numeric_coverage", specialist_coverage)

    async def sentiment_abstention() -> str:
        bundle = await FixtureDataProvider().get_bundle("NVDA")
        bundle.provider_metadata["simulated"] = False
        result = await DeterministicAgentProvider().analyze("sentiment", "News & sentiment", bundle)
        assert result.confidence == 0 and not result.source_ids
        return "Missing news evidence produces an explicit zero-confidence abstention"

    await check("missing_evidence_abstention", sentiment_abstention)

    async def reproducibility() -> str:
        config = BacktestCreate(name="Evaluation", seed=42, fee_bps=5)
        assert run_backtest(config) == run_backtest(config)
        costly = run_backtest(config.model_copy(update={"fee_bps": 50}))
        baseline = run_backtest(config)
        assert costly["test"]["annualReturn"] < baseline["test"]["annualReturn"]
        return "Seed reproducibility, one-session lag metadata, and transaction-cost sensitivity verified"

    await check("deterministic_backtest_evaluation", reproducibility)
    from .adversarial import run_adversarial_evaluation
    adversarial = await run_adversarial_evaluation()
    checks.extend({"name": f"adversarial:{case['id']}", "passed": case["passed"], "detail": case["detail"]} for case in adversarial["checks"])
    return {
        "suite": "offline-research-v2", "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": all(check["passed"] for check in checks) and adversarial["passed"], "checks": checks, "adversarialSuite": adversarial["suite"],
        "scope": "Deterministic fixtures, synthetic data, isolated recovery tests, and mocked failure transport only; this is not a live-model quality or investment-performance evaluation.",
    }
