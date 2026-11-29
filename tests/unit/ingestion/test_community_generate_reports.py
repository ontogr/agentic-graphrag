"""Tests for generate_community_reports batching and fallbacks."""

import importlib.util
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agrag.common.data_models.community import Community
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.ingestion.community import generate_community_reports
from agrag.loaders.types import ErrorPolicy


baml_missing = importlib.util.find_spec("baml_py") is None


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

    @pytest.mark.skipif(baml_missing, reason="baml extra not installed")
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

    @pytest.mark.skipif(baml_missing, reason="baml extra not installed")
    async def test_batch_failure_raises_when_policy_is_raise(self) -> None:
        """RAISE policy propagates a batch failure instead of falling back."""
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

    @pytest.mark.skipif(baml_missing, reason="baml extra not installed")
    async def test_number_outside_batch_keeps_only_its_unreported_template(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A report with an invalid number cannot replace a missing report."""
        entities = [
            Entity(id=uuid4(), label="Person", name=name) for name in ("Ada", "Charles")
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
                title=title,
                summary="Summary",
                rating=2,
                rating_explanation="Evidence is limited.",
                findings=[],
            )
            for number, title in ((3, "Unknown group"), (2, "Report for Charles"))
        ]

        with patch(
            "agrag.llm.baml_client.b.SummarizeCommunities",
            new_callable=AsyncMock,
            return_value=reports,
        ):
            failures = await generate_community_reports(
                communities, {entity.id: entity for entity in entities}
            )

        assert failures == []
        assert [community.title for community in communities] == [
            "Ada",
            "Report for Charles",
        ]
        warnings = [
            r.message for r in caplog.records if "template reports" in r.message
        ]
        assert len(warnings) == 1
        assert "missing for numbers 1" in warnings[0]

    @pytest.mark.skipif(baml_missing, reason="baml extra not installed")
    @pytest.mark.parametrize("policy", [ErrorPolicy.SKIP, ErrorPolicy.RAISE])
    async def test_no_endpoint_respects_policy(
        self, policy: ErrorPolicy, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unconfigured report either uses its template or refuses."""
        for key in (
            "EXTRACTION_LLM_CLIENTS",
            "LLM_BASE_URL",
            "LLM_API_KEY",
            "LLM_MODEL_ID",
        ):
            monkeypatch.delenv(key, raising=False)
        entity = Entity(id=uuid4(), label="Person", name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0,
            rating_explanation="",
            member_ids=[entity.id],
            internal_weight=10.0,
        )

        if policy is ErrorPolicy.RAISE:
            with pytest.raises(
                RuntimeError, match="Community reports need LLM settings"
            ):
                await generate_community_reports(
                    [community], {entity.id: entity}, error_policy=policy
                )
            assert community.title == ""
        else:
            failures = await generate_community_reports(
                [community], {entity.id: entity}, error_policy=policy
            )
            assert failures == []
            assert community.title == "Ada"

    @pytest.mark.skipif(baml_missing, reason="baml extra not installed")
    async def test_report_prompt_receives_member_types(self) -> None:
        """A report batch carries declared member types with descriptions."""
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
        schema = GraphSchema(
            name="test",
            version="1",
            entities=[
                EntityType(label="Agent", description="Any agent"),
                EntityType(label="Person", description="A person", parents=["Agent"]),
            ],
            relations=[],
        )
        with patch("agrag.llm.baml_client.b") as mock_b:
            mock_b.SummarizeCommunities = AsyncMock(
                return_value=[
                    MagicMock(
                        community_number=1,
                        title="T1",
                        summary="S1",
                        rating=5.0,
                        rating_explanation="e",
                        findings=[],
                    )
                ]
            )
            await generate_community_reports([c1], entities_by_id, schema=schema)

            assert mock_b.SummarizeCommunities.call_args.kwargs[
                "type_descriptions"
            ] == [
                {"name": "Agent", "description": "Any agent"},
                {"name": "Person", "description": "A person"},
            ]
