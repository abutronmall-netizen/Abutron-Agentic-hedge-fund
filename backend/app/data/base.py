from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass
class ResearchBundle:
    ticker: str
    report: dict
    sources: list[dict]
    snapshot_id: str
    point_in_time: str
    provider_metadata: dict = field(default_factory=dict)


class ResearchDataProvider(Protocol):
    name: str

    async def get_bundle(self, ticker: str, as_of: datetime | None = None) -> ResearchBundle:
        """Return an immutable, point-in-time research bundle."""
        ...
