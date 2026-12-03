from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..data.base import ResearchBundle


@dataclass
class AgentResult:
    stance: str
    confidence: int
    summary: str
    source_ids: list[int]
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    tool_trace: list[dict] = field(default_factory=list)


class ResearchAgentProvider(Protocol):
    name: str
    model_name: str

    async def analyze(self, role: str, display_name: str, bundle: ResearchBundle) -> AgentResult:
        """Analyze only the sealed bundle. No order or external write tools exist."""
        ...
