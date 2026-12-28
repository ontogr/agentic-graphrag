"""Resolution-stage stats."""

from __future__ import annotations

from pydantic import BaseModel


class ResolutionStats(BaseModel):
    """Resolution-stage results.

    Attributes:
        exact_match_hits: Mentions that matched an already-persisted
            entity via the global exact-match tier.
    """

    exact_match_hits: int = 0
