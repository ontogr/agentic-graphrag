"""Tests for generate_community_reports batching and fallbacks."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agrag.common.data_models.community import Community
from agrag.common.data_models.entity import Entity
from agrag.ingestion.community import generate_community_reports
from agrag.loaders.types import ErrorPolicy


@pytest.fixture
def community_llm_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Provide dummy report settings when the report call itself is patched."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv(
        "EXTRACTION_LLM_CLIENTS",
        json.dumps(
            [
                {
                    "name": "dummy",
                    "provider": "openai-generic",
                    "model": "dummy-model",
                    "base_url": "http://127.0.0.1:9/v1",
                    "api_key": "dummy",
                }
            ]
        ),
    )


@pytest.mark.usefixtures("community_llm_settings")
class TestGenerateCommunityReports:
    """Batched LLM reports with heuristic fallback."""

    @pytest.mark.parametrize(
        ("argument", "value"),
        [("batch_size", 0), ("max_concurrency", 0)],
    )
    async def test_rejects_invalid_batch_arguments_without_communities(
        self, argument: str, value: int
    ) -> None:
        """Reject invalid scheduling values before processing any communities."""
        with pytest.raises(ValueError, match="must be positive"):
            await generate_community_reports([], {}, **{argument: value})

    async def test_out_of_range_rating_is_clamped(self) -> None:
        """An LLM rating outside 0-10 is clamped, not persisted as-is."""
        eids = [uuid4() for _ in range(2)]
        entities_by_id = {
            eid: Entity(id=eid, label="Person", name=f"N{i}", properties={})
            for i, eid in enumerate(eids)
        }
        c1 = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0,
            rating_explanation="",
            member_ids=eids,
            internal_weight=10.0,
        )
        with patch("agrag.llm.baml_client.b") as mock_b:
            mock_b.SummarizeCommunities = AsyncMock(
                return_value=[
                    MagicMock(
                        community_number=1,
                        title="T1",
                        summary="S1",
                        rating=42.0,
                        rating_explanation="e",
                        findings=[],
                    )
                ]
            )
            await generate_community_reports([c1], entities_by_id)
            assert c1.rating == 10.0

    async def test_batch_failure_raises_when_policy_is_raise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RAISE policy propagates a batch failure instead of falling back."""
        monkeypatch.setenv("EXTRACTION_LLM_RETRY", json.dumps({"delay_ms": 0}))
        eids = [uuid4() for _ in range(2)]
        entities_by_id = {
            eid: Entity(id=eid, label="Person", name=f"N{i}", properties={})
            for i, eid in enumerate(eids)
        }
        c1 = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0,
            rating_explanation="",
            member_ids=eids,
            internal_weight=10.0,
        )
        with patch("agrag.llm.baml_client.b") as mock_b:
            mock_b.SummarizeCommunities = AsyncMock(side_effect=RuntimeError("down"))
            with pytest.raises(RuntimeError, match="down"):
                await generate_community_reports(
                    [c1], entities_by_id, error_policy=ErrorPolicy.RAISE
                )
            assert not c1.title

    @pytest.mark.parametrize(
        ("numbers", "expected", "missing_numbers"),
        [
            ([3, 2, 1], [("T1", "llm"), ("T2", "llm"), ("T3", "llm")], []),
            ([1, 3], [("T1", "llm"), ("N1", "template"), ("T3", "llm")], [2]),
            # An unknown number and a repeated one replace no community.
            (
                [1, 1, 3, 99],
                [("N0", "template"), ("N1", "template"), ("T3", "llm")],
                [1, 2],
            ),
        ],
    )
    async def test_report_attaches_to_community_by_number(
        self,
        numbers: list[int],
        expected: list[tuple[str, str]],
        missing_numbers: list[int],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Each report attaches to the community it names, not its position."""
        entities = [
            Entity(id=uuid4(), label="Person", name=f"N{index}") for index in range(3)
        ]
        communities = [
            Community(
                id=uuid4(),
                title="",
                summary="",
                rating=0,
                rating_explanation="",
                member_ids=[entity.id],
                internal_weight=10.0,
            )
            for entity in entities
        ]
        reports = [
            MagicMock(
                community_number=number,
                title=f"T{number}",
                summary=f"S{number}",
                rating=8.0,
                rating_explanation="e",
                findings=[],
            )
            for number in numbers
        ]

        with patch(
            "agrag.llm.baml_client.b.SummarizeCommunities",
            new_callable=AsyncMock,
            return_value=reports,
        ):
            failures = await generate_community_reports(
                communities,
                {entity.id: entity for entity in entities},
                batch_size=3,
            )

        assert failures == []
        assert [(c.title, c.report_source) for c in communities] == expected
        assert [c.summary for c in communities if c.report_source == "llm"] == [
            f"S{title[1:]}" for title, source in expected if source == "llm"
        ]
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert bool(warnings) == bool(missing_numbers)
        for number in missing_numbers:
            assert str(number) in warnings[0].getMessage()

    async def test_batch_failure_under_skip_records_it_and_uses_a_template(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed batch reports each community and still titles it."""
        monkeypatch.setenv("EXTRACTION_LLM_RETRY", json.dumps({"delay_ms": 0}))
        entities = [
            Entity(id=uuid4(), label="Person", name=f"N{index}") for index in range(2)
        ]
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0,
            rating_explanation="",
            member_ids=[entity.id for entity in entities],
            internal_weight=10.0,
        )

        with patch(
            "agrag.llm.baml_client.b.SummarizeCommunities",
            new_callable=AsyncMock,
            side_effect=RuntimeError("down"),
        ):
            failures = await generate_community_reports(
                [community], {entity.id: entity for entity in entities}
            )

        assert [failure.item_id for failure in failures] == [str(community.id)]
        assert community.report_source == "template"
        assert community.title

    @pytest.mark.parametrize("policy", [ErrorPolicy.SKIP, ErrorPolicy.RAISE])
    async def test_no_endpoint_respects_policy(
        self,
        policy: ErrorPolicy,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An unconfigured report either uses its template or refuses."""
        for key in (
            "EXTRACTION_LLM_CLIENTS",
            "LLM_BASE_URL",
            "LLM_API_KEY",
            "LLM_MODEL_NAME",
        ):
            monkeypatch.delenv(key, raising=False)
        entities = [
            Entity(id=uuid4(), label="Person", name=f"N{index}") for index in range(2)
        ]
        entities_by_id = {entity.id: entity for entity in entities}
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0,
            rating_explanation="",
            member_ids=[entity.id for entity in entities],
            internal_weight=10.0,
        )

        if policy is ErrorPolicy.RAISE:
            with pytest.raises(
                RuntimeError, match="Community reports need LLM settings"
            ):
                await generate_community_reports(
                    [community], entities_by_id, error_policy=policy
                )
            assert community.title == ""
        else:
            with caplog.at_level("WARNING"):
                failures = await generate_community_reports(
                    [community], entities_by_id, error_policy=policy
                )
            assert failures == []
            assert community.title == "N0, N1"
            assert any("template reports" in r.message for r in caplog.records)
