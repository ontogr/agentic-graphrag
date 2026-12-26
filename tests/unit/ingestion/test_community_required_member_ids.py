"""Tests for required_member_ids threshold scoping."""

from uuid import uuid4

import pytest

from agrag.common.data_models.community import Community
from agrag.ingestion.community import required_member_ids


class TestRequiredMemberIds:
    """required_member_ids respects thresholds."""

    @pytest.mark.parametrize(
        ("internal_weight", "expected_count"),
        [(10.0, 4), (1.0, 3)],
        ids=["llm-truncated", "template-top3"],
    )
    def test_members_needed_depend_on_report_tier(
        self, internal_weight: float, expected_count: int
    ) -> None:
        """An LLM community gives its prompt members and a template one its top 3."""
        eids = [uuid4() for _ in range(10)]
        comm = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0,
            rating_explanation="",
            member_ids=eids,
            internal_weight=internal_weight,
        )
        needed = required_member_ids(
            [comm], min_importance_for_llm_report=5.0, max_members_per_prompt=4
        )
        assert needed == set(eids[:expected_count])
