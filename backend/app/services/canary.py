from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

from ..agents.base import ResearchAgentProvider
from ..agents.validation import validate_summary
from ..config import settings
from ..data.base import ResearchDataProvider
from ..data.fixture import AGENT_VIEWS
from ..data.quality import validate_bundle


async def run_canary(data: ResearchDataProvider, agents: ResearchAgentProvider, tickers: list[str], simulated: bool = False, max_cost_usd: float | None = None) -> dict:
    started = datetime.now(timezone.utc)
    records = []
    total_input = total_output = 0
    total_cost = 0.0
    for ticker in tickers:
        record = {"ticker": ticker.upper(), "status": "running", "agents": [], "providerFailures": []}
        records.append(record)
        issuer_started = time.perf_counter()
        try:
            bundle = await asyncio.wait_for(data.get_bundle(ticker.upper()), timeout=120)
            validate_bundle(bundle)
            record.update({"snapshot": bundle.snapshot_id, "sourceHashes": {str(source["source_key"]): source["content_hash"] for source in bundle.sources}, "pointInTime": bundle.point_in_time, "providerMetadata": bundle.provider_metadata, "dataQualityWarnings": bundle.report.get("data_quality_warnings", [])})
            for view in AGENT_VIEWS:
                agent_started = time.perf_counter()
                try:
                    result = await asyncio.wait_for(agents.analyze(view["role"], view["display_name"], bundle), timeout=settings.model_timeout_seconds + 5)
                    validate_summary(result.summary, result.source_ids, {source["source_key"] for source in bundle.sources}, {"report": bundle.report, "sources": bundle.sources})
                    cost = result.input_tokens / 1_000_000 * settings.model_input_cost_per_million + result.output_tokens / 1_000_000 * settings.model_output_cost_per_million
                    total_input += result.input_tokens
                    total_output += result.output_tokens
                    total_cost += cost
                    if max_cost_usd is not None and total_cost > max_cost_usd:
                        raise ValueError(f"Canary cost ceiling exceeded: ${total_cost:.6f} > ${max_cost_usd:.6f}")
                    record["agents"].append({"role": view["role"], "passed": True, "latencyMs": round((time.perf_counter() - agent_started) * 1000, 2), "citations": result.source_ids, "inputTokens": result.input_tokens, "outputTokens": result.output_tokens, "estimatedCostUsd": cost, "model": result.model})
                except Exception as error:
                    record["providerFailures"].append({"stage": view["role"], "error": f"{type(error).__name__}: {error}"})
                    record["agents"].append({"role": view["role"], "passed": False, "latencyMs": round((time.perf_counter() - agent_started) * 1000, 2)})
        except Exception as error:
            record["providerFailures"].append({"stage": "data_bundle", "error": f"{type(error).__name__}: {error}"})
        record["latencyMs"] = round((time.perf_counter() - issuer_started) * 1000, 2)
        record["status"] = "passed" if not record["providerFailures"] and len(record["agents"]) == len(AGENT_VIEWS) and not record.get("providerMetadata", {}).get("stale_sources") else "failed"
    return {
        "suite": "controlled-public-model-canary-v1",
        "startedAt": started.isoformat(), "completedAt": datetime.now(timezone.utc).isoformat(),
        "mode": "simulated" if simulated else "live-external",
        "dataProvider": data.name, "agentProvider": agents.name, "model": agents.model_name, "costCeilingUsd": max_cost_usd,
        "passed": bool(records) and all(record["status"] == "passed" for record in records),
        "issuers": records,
        "totals": {"inputTokens": total_input, "outputTokens": total_output, "estimatedCostUsd": total_cost, "latencyMs": sum(record["latencyMs"] for record in records)},
        "acceptance": "Every issuer and specialist completed with valid citations/numerics, no provider failures, and no stale-if-error sources.",
        "limitations": "Estimated cost uses configured per-million rates and returned usage. This canary does not establish investment performance or live-trading readiness.",
    }
