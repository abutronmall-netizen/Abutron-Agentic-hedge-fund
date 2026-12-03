from __future__ import annotations

import pytest

from app.agents.deterministic import DeterministicAgentProvider
from app.data.fixture import AGENT_VIEWS, FixtureDataProvider


@pytest.mark.asyncio
async def test_every_specialist_is_bounded_and_cites_fixture_sources():
    bundle = await FixtureDataProvider().get_bundle("NVDA")
    provider = DeterministicAgentProvider()
    for view in AGENT_VIEWS:
        result = await provider.analyze(view["role"], view["display_name"], bundle)
        assert set(result.source_ids).issubset({1, 2, 3, 4})
        assert result.tool_trace[0]["write_access"] is False


@pytest.mark.asyncio
async def test_public_bundle_without_news_does_not_invent_sentiment():
    bundle = await FixtureDataProvider().get_bundle("NVDA")
    bundle.provider_metadata["simulated"] = False
    result = await DeterministicAgentProvider().analyze("sentiment", "News & sentiment", bundle)
    assert result.stance == "Insufficient evidence"
    assert result.confidence == 0
    assert result.source_ids == []
