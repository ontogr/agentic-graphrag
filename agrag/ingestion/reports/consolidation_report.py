"""Graph.consolidate()'s result type."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agrag.common.data_models.stage_failure import StageFailure
from agrag.ingestion.resolved_entities import MatchDecision


class ConsolidationReport(BaseModel):
    """Report from Graph.consolidate().

    Attributes:
        would_match: Confirmed non-exact matches found, whether applied or not.
        applied: Whether the matches were applied.
        failures: Failures reading the candidates of an entity, which that
            entity then skips, and failures writing a match graph or
            rebuilding resolved entities. Only the candidate read failures
            appear when apply is False.
        questions_asked: Questions built, one per entity with similar entities.
        questions_answered: Questions the server LLM answered.
        questions_pending: Questions with no answer yet.
        failed_llm_requests: LLM verification requests that raised, summed
            over all labels. Their pairs are undecided and not merged.
        refused_matches: Confirmed matches the admission check refused.
    """

    would_match: list[MatchDecision] = Field(default_factory=list)
    applied: bool = False
    failures: list[StageFailure] = Field(default_factory=list)
    questions_asked: int = 0
    questions_answered: int = 0
    questions_pending: int = 0
    failed_llm_requests: int = 0
    refused_matches: int = 0
