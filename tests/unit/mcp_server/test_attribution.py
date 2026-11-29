"""Tests for attributing delivered reads to tasks."""

from datetime import UTC, datetime
from uuid import uuid4

from agrag.common.data_models.decision import Decision, DecisionHit
from agrag.mcp_server.attribution import delivered_decision_ids


class TestDeliveredDecisionIds:
    """Decision ids are read from every shape a decision tool returns."""

    def test_reads_ids_from_a_list_of_search_hits(self) -> None:
        """Every hit of a search result counts as delivered."""
        decisions = [
            Decision.model_construct(id=uuid4(), created_at=datetime.now(UTC))
            for _ in range(2)
        ]
        hits = [DecisionHit.model_construct(decision=item) for item in decisions]

        assert delivered_decision_ids(hits) == sorted(
            str(item.id) for item in decisions
        )
