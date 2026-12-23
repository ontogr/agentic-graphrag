"""Resolution-stage stats."""

from __future__ import annotations

from pydantic import BaseModel


class ResolutionStats(BaseModel):
    """Resolution-stage results.

    Attributes:
        exact_match_hits: Mentions that matched an already-persisted
            entity via the global exact-match tier.
        in_batch_groups: Groups of two or more mentions from this batch that
            share a label, a normalized name and a passage. Unmatched mentions
            are not groups.
    """

    exact_match_hits: int = 0
    in_batch_groups: int = 0
