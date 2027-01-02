"""Graph.consolidate()'s result type."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agrag.common.data_models.stage_failure import StageFailure
from agrag.ingestion.resolved_entities import MatchDecision


class ConsolidationReport(BaseModel):
    """Report from Graph.consolidate().

    Attributes:
        would_match: Matches the server LLM chose in this pass, whether applied
            or not.
        applied: Whether the matches were applied.
        failures: Failures reading the candidates of an entity, which that
            entity then skips, and failures writing a match graph or
            rebuilding resolved entities. Only the candidate read failures
            appear when apply is False.
        questions_asked: Questions built, one per entity with similar entities.
        questions_answered: Questions the server LLM answered.
        questions_pending: Questions open in the graph after the call, counted as
            the pending work list counts them, re-evaluations included. Questions
            about similar names are not counted while a question about equal
            names is open. A dry run stores nothing, so it reports the questions
            that were open before the call.
        failed_llm_requests: Server LLM requests that raised. Their questions
            stay pending and nothing is merged for them.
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
