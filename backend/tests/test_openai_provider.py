from __future__ import annotations

import json

import httpx
import pytest

from app.agents.openai_compatible import OpenAICompatibleProvider
from app.config import settings
from app.data.fixture import FixtureDataProvider


@pytest.mark.asyncio
async def test_openai_compatible_provider_validates_response_and_budget():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append((request, payload))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"stance": "Constructive", "confidence": 70, "summary": "Revenue growth was 62.0% [1].", "source_ids": [1]})}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        })

    previous = {key: getattr(settings, key) for key in ("model_api_key", "model_input_cost_per_million", "model_output_cost_per_million")}
    object.__setattr__(settings, "model_api_key", "server-secret")
    object.__setattr__(settings, "model_input_cost_per_million", 1.0)
    object.__setattr__(settings, "model_output_cost_per_million", 2.0)
    try:
        bundle = await FixtureDataProvider().get_bundle("NVDA")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://model.test") as client:
            result = await OpenAICompatibleProvider(client).analyze("fundamental", "Fundamental research", bundle)
    finally:
        for key, value in previous.items():
            object.__setattr__(settings, key, value)

    assert result.source_ids == [1]
    assert result.input_tokens == 100
    assert result.output_tokens == 20
    request, payload = requests[0]
    assert request.headers["authorization"] == "Bearer server-secret"
    assert payload["max_tokens"] == settings.model_max_output_tokens
    assert payload["temperature"] == 0
    assert result.tool_trace[0]["write_access"] is False


@pytest.mark.asyncio
async def test_openai_compatible_provider_rejects_fabricated_number():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"stance": "Constructive", "confidence": 90, "summary": "Revenue grew 999% [1].", "source_ids": [1]})}}]})

    bundle = await FixtureDataProvider().get_bundle("NVDA")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://model.test") as client:
        with pytest.raises(ValueError, match="unsupported numeric"):
            await OpenAICompatibleProvider(client).analyze("fundamental", "Fundamental research", bundle)
