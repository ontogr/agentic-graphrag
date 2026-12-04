"""Integration tests for client match, description and report work."""

import asyncio
import importlib.util
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import pytest

from agrag.common.data_models.client_enrichment import ItemOutcome, UnverifiedPair
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.community import COMMUNITY_LABEL, Community
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.resolved_entity import RESOLVED_ENTITY_LABEL
from agrag.common.data_models.vector_record import Distance, VectorKind, VectorRecord
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.entities import load_entities
from agrag.ingestion import _resolution_maintenance as maintenance_module
from agrag.ingestion import extract as extract_module
from agrag.ingestion import merge as merge_module
from agrag.ingestion.client_work import matches as matches_module
from agrag.ingestion.client_work.communities import (
    apply_community_report,
    list_pending_communities,
)
from agrag.ingestion.client_work.descriptions import (
    apply_description_summary,
    list_pending_descriptions,
)
from agrag.ingestion.client_work.matches import (
    apply_match_verdict,
    list_pending_matches,
    store_unverified_matches,
)
from agrag.ingestion.community import generate_community_reports
from agrag.ingestion.graph import Graph
from agrag.ingestion.match_blocks import write_model_blocks
from agrag.ingestion.merge import apply_merge, compute_merge, no_llm_descriptions
from agrag.ingestion.resolve import resolver as resolver_module
from agrag.ingestion.resolve.resolver import (
    ResolutionGroup,
    ResolutionResult,
)
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import ExtractionSettings
from agrag.ingestion.vector_sync import VectorSync
from agrag.schema.errors import StaleSchemaError
from tests.integration._backend import build_test_store, isolated_test_store
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration.ingestion.test_schema_change_update import (
    _document,
    _KeywordExtractor,
)


neo4j_missing = importlib.util.find_spec("neo4j") is None

FAKE_EMBEDDING_DIMENSIONS = 4


class _FixedEmbedder(Embedder):
    """Deterministic embedder for client work tests."""

    model = "fixed"

    async def dimensions(self) -> int:
        """Return a small fixed dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return a constant vector for every text."""
        return [[0.25] * FAKE_EMBEDDING_DIMENSIONS for _ in texts]


_BAND_VECTORS: dict[str, list[float]] = {
    "Ada Lovelace": [1.0, 0.0, 0.0, 0.0],
    "Ada Byron": [0.9, 0.43588989, 0.0, 0.0],
}


class _BandEmbedder(Embedder):
    """Embedder that puts two names between the discard and merge thresholds."""

    model = "band"

    async def dimensions(self) -> int:
        """Return the fixed test dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the band vectors, and an unrelated vector for any other text."""
        return [_BAND_VECTORS.get(text, [0.0, 0.0, 0.0, 1.0]) for text in texts]


def _schema(label: str) -> GraphSchema:
    """Build the schema used by one isolated test graph."""
    return GraphSchema(
        name="client-work",
        version="1",
        entities=[EntityType(label=label, description="A person")],
        relations=[
            RelationType(
                label="KNOWS",
                description="A known relation",
                patterns=[(label, label)],
            )
        ],
    )


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestClientEnrichmentWork:
    """Client work is stored, listed, applied and guarded on a real store."""

    async def test_undecided_pair_listed_and_match_verdict_merges(self) -> None:
        """A client match writes one MATCHES edge and closes the pending pair."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.91
                    )
                ],
            )

            items = await list_pending_matches(store, limit=10)
            assert len(items) == 1
            assert set(items[0]["input"]["pair"]) == {str(first.id), str(second.id)}

            outcome = await apply_match_verdict(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"verdict": "match", "reasoning": "same person"},
                schema=schema,
                embedder=_FixedEmbedder(),
            )
            assert outcome["status"] == "applied"

            rows = await store.execute_read(
                "MATCH (a)-[m:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN count(m) AS matches",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert rows[0]["matches"] == 1
            checked = await store.execute_read(
                "MATCH ()-[u:UNVERIFIED_MATCH]->() "
                "WHERE u.state = 'checked' RETURN count(u) AS checked",
                {},
            )
            assert checked[0]["checked"] == 1
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    async def test_no_match_splits_existing_match(self) -> None:
        """A rejected existing match is deactivated and its group split."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Grace")
        ids = [str(first.id), str(second.id)]
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[first, second],
                llm_enabled=False,
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.9
                    )
                ],
            )
            item = (await list_pending_matches(store, limit=10))[0]
            outcome = await apply_match_verdict(
                store,
                item_id=item["item_id"],
                content_version=item["content_version"],
                output={"verdict": "no_match", "reasoning": "different people"},
                schema=schema,
                embedder=_FixedEmbedder(),
            )
            assert outcome["status"] == "applied"
            rows = await store.execute_read(
                "MATCH (a)-[m:MATCHES]->(b) WHERE a.id IN $ids AND b.id IN $ids "
                "AND m.active = true RETURN count(m) AS count",
                {"ids": ids},
            )
            assert rows[0]["count"] == 0
            rows = await store.execute_read(
                "MATCH (a)-[b:KEEP_APART]-(c) WHERE a.id IN $ids AND c.id IN $ids "
                "RETURN count(b) AS count",
                {"ids": ids},
            )
            assert rows[0]["count"] > 0
            rows = await store.execute_read(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(id IN n.member_ids WHERE id IN $ids) "
                "RETURN n.id AS id",
                {"ids": ids},
            )
            assert len(rows) == 0
            assert await list_pending_matches(store, limit=10) == []
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(id IN n.member_ids WHERE id IN $ids) "
                "DETACH DELETE n",
                {"ids": ids},
            )
            await store.close()

    async def test_match_retry_repairs_failed_embedding(self) -> None:
        """Retrying a committed match restores its resolved entity vector."""

        class FailingEmbedder(_FixedEmbedder):
            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                raise RuntimeError("embedding unavailable")

        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Grace")
        ids = [str(first.id), str(second.id)]
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.9
                    )
                ],
            )
            item = (await list_pending_matches(store, limit=10))[0]
            kwargs = {
                "item_id": item["item_id"],
                "content_version": item["content_version"],
                "output": {"verdict": "match", "reasoning": "same"},
                "schema": _schema(label),
            }
            with pytest.raises(RuntimeError, match="embedding unavailable"):
                await apply_match_verdict(store, embedder=FailingEmbedder(), **kwargs)
            outcome = await apply_match_verdict(
                store, embedder=_FixedEmbedder(), **kwargs
            )
            assert outcome["status"] == "unchanged"
            rows = await store.execute_read(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(id IN n.member_ids WHERE id IN $ids) "
                "RETURN n.embedding AS vector",
                {"ids": ids},
            )
            assert rows[0]["vector"] == [0.25] * FAKE_EMBEDDING_DIMENSIONS
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(id IN n.member_ids WHERE id IN $ids) DETACH DELETE n",
                {"ids": ids},
            )
            await store.close()

    async def test_client_mode_reevaluate_keeps_deactivation_llm_disabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Rebuilding a remaining group during reevaluation stays LLM-free."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first = Entity(
            id=uuid4(), label=label, name="Ada", properties={"description": "one"}
        )
        second = Entity(
            id=uuid4(), label=label, name="Augusta", properties={"description": "two"}
        )
        third = Entity(
            id=uuid4(), label=label, name="Byron", properties={"description": "three"}
        )
        graph = await Graph.open(
            schema=schema,
            graph_store=store,
            embedder=_FixedEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
        )

        async def no_match(*args: Any, **kwargs: Any) -> ResolutionResult:
            return ResolutionResult(
                groups=[
                    ResolutionGroup(entity_indices=[0]),
                    ResolutionGroup(entity_indices=[1]),
                ],
                matches=[],
                no_match_pairs=[(0, 1)],
            )

        original_resolve_description = merge_module.resolve_description

        async def require_llm_disabled(*args: Any, **kwargs: Any) -> Any:
            assert kwargs["llm_enabled"] is False
            return await original_resolve_description(*args, **kwargs)

        match_at = datetime.now(UTC)
        try:
            await store.upsert_nodes(
                label,
                [
                    first.to_node_record(),
                    second.to_node_record(),
                    third.to_node_record(),
                ],
            )
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="test",
                        decided_at=match_at,
                    ),
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=third.id,
                        comparator="test",
                        decided_at=match_at,
                    ),
                ],
                graph_store=store,
                schema=schema,
                members=[first, second, third],
                llm_enabled=False,
            )

            monkeypatch.setattr(maintenance_module, "resolve_among", no_match)
            monkeypatch.setattr(
                merge_module, "resolve_description", require_llm_disabled
            )

            report = await graph.reevaluate([first.id, second.id])

            assert len(report.matches_removed) == 1
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": [str(first.id), str(second.id), str(third.id)]},
            )
            await store.close()

    async def test_uncertain_pair_not_listed_again(self) -> None:
        """An uncertain verdict closes the pair so it is no longer listed."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.7
                    )
                ],
            )
            items = await list_pending_matches(store, limit=10)
            outcome = await apply_match_verdict(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"verdict": "uncertain", "reasoning": "not enough text"},
                schema=_schema(label),
                embedder=_FixedEmbedder(),
            )
            assert outcome["status"] == "applied"
            assert await list_pending_matches(store, limit=10) == []
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    async def test_joined_description_pending_until_summary_applied(self) -> None:
        """A joined description stays pending until a client summary is applied."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            items = await list_pending_descriptions(store, limit=10)
            assert len(items) == 1
            assert items[0]["input"]["description_sources"] == ["first", "second"]

            outcome = await apply_description_summary(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"description": "Acme builds things"},
                embedder=_FixedEmbedder(),
            )
            assert outcome["status"] == "applied"
            rows = await store.execute_read(
                f"MATCH (e:{label} {{id: $id}}) "
                "RETURN e.description AS description, "
                "e.description_state AS state",
                {"id": str(entity.id)},
            )
            assert rows == [
                {"description": "Acme builds things", "state": "summarized"}
            ]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_later_mention_extends_sources_not_joined_text(self) -> None:
        """A later mention extends stored sources instead of nesting joined text."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            existing = (await load_entities(store, [entity.id]))[entity.id]
            mention = ExtractedEntity(
                label=label,
                text="Acme",
                chunk_id=uuid4(),
                char_start=0,
                char_end=4,
                properties={"description": "third"},
            )
            plan, failures = await compute_merge(
                existing_entities=[existing],
                mentions=[mention],
                schema=schema,
                llm_enabled=False,
            )
            assert failures == []
            assert plan.survivor.description_sources == ["first", "second", "third"]
            assert plan.survivor.properties["description"] == "first | second | third"
            await store.upsert_nodes(label, [plan.survivor.to_node_record()])
            items = await list_pending_descriptions(store, limit=10)
            assert items[0]["input"]["description_sources"] == [
                "first",
                "second",
                "third",
            ]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_server_merge_clears_pending_description_metadata(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A server summary replaces stale client description work."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        mention = ExtractedEntity(
            label=label,
            text="Acme",
            chunk_id=uuid4(),
            char_start=0,
            char_end=4,
            properties={"description": "third"},
        )

        async def summarize(*args: Any, **kwargs: Any) -> tuple[str, bool, None]:
            return "updated summary", True, None

        monkeypatch.setattr(merge_module, "resolve_description", summarize)
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            existing = (await load_entities(store, [entity.id]))[entity.id]
            plan, failures = await compute_merge(
                existing_entities=[existing],
                mentions=[mention],
                schema=schema,
                llm_enabled=True,
            )
            assert failures == []
            await apply_merge(plan, graph_store=store, schema=schema)

            rows = await store.execute_read(
                f"MATCH (e:{label} {{id: $id}}) "
                "RETURN e.description AS description, "
                "e.description_state AS state, "
                "e.description_sources AS sources",
                {"id": str(entity.id)},
            )

            assert rows == [
                {
                    "description": "updated summary",
                    "state": "summarized",
                    "sources": [],
                }
            ]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_only_heavy_communities_are_pending_templates(self) -> None:
        """Only communities at the importance floor are left pending."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        heavy = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=6.0,
        )
        light = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=2.0,
        )
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await generate_community_reports(
                [heavy, light],
                {member.id: member},
                schema=schema,
                llm_enabled=False,
            )
            assert heavy.report_source == "pending"
            assert light.report_source == "template"
            await store.upsert_nodes(
                COMMUNITY_LABEL,
                [heavy.to_node_record(), light.to_node_record()],
            )
            items = await list_pending_communities(store, limit=8, schema=schema)
            assert [item["item_id"] for item in items] == [str(heavy.id)]
        finally:
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_listed_community_replaced_by_rerun_is_not_found(self) -> None:
        """An item for a replaced community is reported as not found."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
        )
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            assert len(items) == 1
            await store.execute_write(
                f"MATCH (c:{COMMUNITY_LABEL} {{id: $id}}) DETACH DELETE c",
                {"id": str(community.id)},
            )
            outcome = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={
                    "title": "A new report",
                    "summary": "Ada works here",
                    "rating": 5.0,
                    "rating_explanation": "small group",
                    "findings": [],
                },
                embedder=_FixedEmbedder(),
                schema=schema,
            )
            assert outcome["status"] == "not_found"
        finally:
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_reversed_pair_keeps_one_unverified_edge(self) -> None:
        """A pair stored in either order keeps a single unverified edge."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=second.id, entity_b_id=first.id, similarity=0.91
                    )
                ],
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.91
                    )
                ],
            )
            rows = await store.execute_read(
                "MATCH (a)-[u:UNVERIFIED_MATCH]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids RETURN count(u) AS edges",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert rows[0]["edges"] == 1
            assert len(await list_pending_matches(store, limit=10)) == 1
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    @pytest.mark.parametrize("verdict", ["match", "no_match", "uncertain"])
    async def test_verdict_is_stale_when_pair_changes_before_its_write(
        self, verdict: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A pair that changes after the first check takes no verdict."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        reached = asyncio.Event()
        release = asyncio.Event()
        original_match_write = matches_module.write_matches_and_rebuild
        original_run_in_transaction = store.run_in_transaction

        async def pause_match_write(*args: Any, **kwargs: Any) -> Any:
            reached.set()
            await release.wait()
            return await original_match_write(*args, **kwargs)

        async def pause_transaction(work: Any) -> Any:
            reached.set()
            await release.wait()
            return await original_run_in_transaction(work)

        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.91
                    )
                ],
            )
            item = (await list_pending_matches(store, limit=10))[0]
            if verdict == "match":
                monkeypatch.setattr(
                    matches_module, "write_matches_and_rebuild", pause_match_write
                )
            else:
                monkeypatch.setattr(store, "run_in_transaction", pause_transaction)

            async with asyncio.timeout(20):
                answer = asyncio.create_task(
                    apply_match_verdict(
                        store,
                        item_id=item["item_id"],
                        content_version=item["content_version"],
                        output={"verdict": verdict, "reasoning": verdict},
                        schema=_schema(label),
                        embedder=_FixedEmbedder(),
                    )
                )
                await reached.wait()
                await store.execute_write(
                    f"MATCH (n:{label} {{id: $id}}) SET n.name = 'Grace Hopper'",
                    {"id": str(first.id)},
                )
                release.set()
                outcome = await answer

            assert outcome["status"].value == "stale"
            rows = await store.execute_read(
                f"MATCH (a:{label})-[r]->(b:{label}) "
                "WHERE type(r) IN ['MATCHES', 'KEEP_APART'] "
                "RETURN count(r) AS written"
            )
            assert rows[0]["written"] == 0
            assert len(await list_pending_matches(store, limit=10)) == 1
        finally:
            release.set()
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    @pytest.mark.parametrize("appears", [True, False], ids=["appears", "disappears"])
    async def test_no_match_is_stale_when_active_match_changes(
        self, appears: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A concurrent change to the active match leaves the pair pending."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Grace")
        ids = [str(first.id), str(second.id)]
        reached, release = asyncio.Event(), asyncio.Event()
        original_transaction = store.run_in_transaction
        original_deactivate = matches_module.deactivate_match_and_rebuild

        async def create_match() -> None:
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[first, second],
                llm_enabled=False,
            )

        async def pause_transaction(work: Any) -> Any:
            if work.__name__ == "write_no_match":
                reached.set()
                await release.wait()
            return await original_transaction(work)

        async def pause_deactivate(*args: Any, **kwargs: Any) -> Any:
            reached.set()
            await release.wait()
            return await original_deactivate(*args, **kwargs)

        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            if not appears:
                await create_match()
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.9
                    )
                ],
            )
            item = (await list_pending_matches(store, limit=10))[0]
            if appears:
                monkeypatch.setattr(store, "run_in_transaction", pause_transaction)
            else:
                monkeypatch.setattr(
                    matches_module, "deactivate_match_and_rebuild", pause_deactivate
                )
            async with asyncio.timeout(20):
                answer = asyncio.create_task(
                    apply_match_verdict(
                        store,
                        item_id=item["item_id"],
                        content_version=item["content_version"],
                        output={"verdict": "no_match", "reasoning": "different"},
                        schema=schema,
                        embedder=_FixedEmbedder(),
                    )
                )
                await reached.wait()
                if appears:
                    await create_match()
                else:
                    await original_deactivate(
                        match_id_for(first.id, second.id),
                        graph_store=store,
                        schema=schema,
                        llm_enabled=False,
                    )
                release.set()
                outcome = await answer
            assert outcome["status"].value == "stale"
            rows = await store.execute_read(
                "MATCH (a)-[r]->(b) WHERE a.id IN $ids AND b.id IN $ids "
                "AND ((type(r) = 'MATCHES' AND r.active = true) "
                "OR type(r) = 'KEEP_APART') "
                "RETURN type(r) AS kind",
                {"ids": ids},
            )
            assert [row["kind"] for row in rows] == (["MATCHES"] if appears else [])
            assert len(await list_pending_matches(store, limit=10)) == 1
        finally:
            release.set()
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(id IN n.member_ids WHERE id IN $ids) DETACH DELETE n",
                {"ids": ids},
            )
            await store.close()

    @pytest.mark.parametrize("first_answer", ["no_match", "match"])
    async def test_concurrent_match_and_no_match_write_only_one_answer(  # noqa: PLR0915
        self, first_answer: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Concurrent answers serialize their graph write and pair close."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        schema = _schema(label)
        entered_write = asyncio.Event()
        release_write = asyncio.Event()
        original_match_write = matches_module.write_matches_and_rebuild

        async def pause_match_write(*args: Any, **kwargs: Any) -> Any:
            entered_write.set()
            await release_write.wait()
            return await original_match_write(*args, **kwargs)

        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.91
                    )
                ],
            )
            items = await list_pending_matches(store, limit=10)
            assert len(items) == 1
            item = items[0]
            if first_answer == "no_match":
                monkeypatch.setattr(
                    matches_module, "write_matches_and_rebuild", pause_match_write
                )
                delayed_verdict = "match"
                early_verdict = "no_match"
            else:
                original_run_in_transaction = store.run_in_transaction

                async def pause_no_match_transaction(work: Any) -> Any:
                    if work.__name__ == "write_no_match":
                        entered_write.set()
                        await release_write.wait()
                    return await original_run_in_transaction(work)

                monkeypatch.setattr(
                    store, "run_in_transaction", pause_no_match_transaction
                )
                delayed_verdict = "no_match"
                early_verdict = "match"

            async def submit_verdict(verdict: str) -> ItemOutcome:
                return await apply_match_verdict(
                    store,
                    item_id=item["item_id"],
                    content_version=item["content_version"],
                    output={"verdict": verdict, "reasoning": verdict},
                    schema=schema,
                    embedder=_FixedEmbedder(),
                )

            async with asyncio.timeout(20):
                delayed = asyncio.create_task(submit_verdict(delayed_verdict))
                await entered_write.wait()
                early = await submit_verdict(early_verdict)
                release_write.set()
                late = await delayed

            assert sorted([early["status"].value, late["status"].value]) == [
                "applied",
                "stale",
            ]
            assert (
                sum(outcome["status"].value == "applied" for outcome in (early, late))
                == 1
            )
            match_rows = await store.execute_read(
                "MATCH (a)-[m:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN count(m) AS matches",
                {"ids": [str(first.id), str(second.id)]},
            )
            block_rows = await store.execute_read(
                "MATCH (a)-[block:KEEP_APART]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN count(block) AS blocks",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert match_rows[0]["matches"] + block_rows[0]["blocks"] == 1
        finally:
            release_write.set()
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    async def test_refused_match_is_not_reported_as_applied(self) -> None:
        """A match that keep-apart rules refuse fails and writes no edge."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await write_model_blocks(store, [(first.id, second.id)])
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.91
                    )
                ],
            )
            items = await list_pending_matches(store, limit=10)
            outcome = await apply_match_verdict(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"verdict": "match", "reasoning": "same person"},
                schema=_schema(label),
                embedder=_FixedEmbedder(),
            )
            assert outcome["status"] == "failed"
            rows = await store.execute_read(
                "MATCH (a)-[m:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids RETURN count(m) AS matches",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert rows[0]["matches"] == 0
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.execute_write("MATCH (n:MatchBlock) DETACH DELETE n")
            await store.close()

    async def test_conflicting_report_after_client_write_is_refused(self) -> None:
        """A different report for a client-written community fails."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
        )
        report = {
            "title": "A report",
            "summary": "Ada works here",
            "rating": 5.0,
            "rating_explanation": "small group",
            "findings": [],
        }
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            original = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output=report,
                embedder=_FixedEmbedder(),
                schema=schema,
            )
            assert original["status"] == "applied"
            conflicting = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={**report, "summary": "Ada leads here"},
                embedder=_FixedEmbedder(),
                schema=schema,
            )
            assert conflicting["status"] == "failed"
        finally:
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_listed_match_carries_the_text_its_version_hashes(self) -> None:
        """A listed pair includes the entity text used for its content version."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=first.id, entity_b_id=second.id, similarity=0.91
                    )
                ],
            )
            items = await list_pending_matches(store, limit=10)
            names = sorted(
                str(entity["name"])
                for entity in cast(
                    list[dict[str, object]], items[0]["input"]["entities"]
                )
            )
            assert names == ["Ada", "Ada Lovelace"]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    async def test_listed_community_carries_the_summaries_its_version_hashes(
        self,
    ) -> None:
        """A listed community includes the member summaries its version hashes."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
        )
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            summaries = cast(list[object], items[0]["input"]["entity_summaries"])
            assert any("Ada" in str(summary) for summary in summaries)
        finally:
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_pending_description_sources_all_reach_the_merge(self) -> None:
        """Every pending source takes part in a later mention's description merge."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            existing = (await load_entities(store, [entity.id]))[entity.id]
            mention = ExtractedEntity(
                label=label,
                text="Acme",
                chunk_id=uuid4(),
                char_start=0,
                char_end=4,
                properties={"description": "third"},
            )
            with no_llm_descriptions():
                plan, _ = await compute_merge(
                    existing_entities=[existing],
                    mentions=[mention],
                    schema=schema,
                )
            assert plan.survivor.properties["description"] == ("first | second | third")
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_report_is_stale_when_member_changes_during_embedding(self) -> None:
        """Reject a report if a member changes while its embedding is computed."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(
            id=uuid4(), label=label, name="Ada", properties={"description": "old"}
        )
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            report_source="pending",
        )
        started = asyncio.Event()
        release = asyncio.Event()

        class PausingEmbedder(_FixedEmbedder):
            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                started.set()
                await asyncio.wait_for(release.wait(), timeout=10)
                return await super().embed(texts)

        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            item = (await list_pending_communities(store, limit=8, schema=schema))[0]
            task = asyncio.create_task(
                apply_community_report(
                    store,
                    item_id=item["item_id"],
                    content_version=item["content_version"],
                    output={
                        "title": "New",
                        "summary": "Old facts",
                        "rating": 5.0,
                        "rating_explanation": "group",
                        "findings": [],
                    },
                    embedder=PausingEmbedder(),
                    schema=schema,
                )
            )
            await asyncio.wait_for(started.wait(), timeout=10)
            await store.execute_write(
                f"MATCH (n:{label} {{id: $id}}) SET n.description = $description",
                {"id": str(member.id), "description": "changed"},
            )
            release.set()
            outcome = await asyncio.wait_for(task, timeout=10)
            assert outcome["status"] == "stale"
            rows = await store.execute_read(
                f"MATCH (c:{COMMUNITY_LABEL} {{id: $id}}) "
                "RETURN c.title AS title, c.report_source AS source",
                {"id": str(community.id)},
            )
            assert rows == [{"title": "", "source": "pending"}]
        finally:
            release.set()
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_applied_report_replaces_the_stored_embedding(self) -> None:
        """A client report replaces the template vector stored on the community."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
            embedding=[0.9] * FAKE_EMBEDDING_DIMENSIONS,
        )
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            outcome = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={
                    "title": "A new report",
                    "summary": "Ada works here",
                    "rating": 5.0,
                    "rating_explanation": "small group",
                    "findings": [],
                },
                embedder=_FixedEmbedder(),
                schema=schema,
            )
            assert outcome["status"] == "applied"
            rows = await store.execute_read(
                f"MATCH (c:{COMMUNITY_LABEL} {{id: $id}}) RETURN c.embedding AS vector",
                {"id": str(community.id)},
            )
            assert [float(value) for value in rows[0]["vector"]] == pytest.approx(
                [0.25] * FAKE_EMBEDDING_DIMENSIONS
            )
        finally:
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_failed_report_embedding_leaves_the_item_retryable(self) -> None:
        """An embedding failure fails the report and keeps it pending."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
        )
        report = {
            "title": "A report",
            "summary": "Ada works here",
            "rating": 5.0,
            "rating_explanation": "small group",
            "findings": [],
        }

        class _FlakyEmbedder(_FixedEmbedder):
            def __init__(self) -> None:
                self.calls = 0

            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("embedding unavailable")
                return await super().embed(texts)

        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            embedder = _FlakyEmbedder()
            failed_attempt = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output=report,
                embedder=embedder,
                schema=schema,
            )
            assert failed_attempt["status"] == "failed"
            pending = await list_pending_communities(store, limit=8, schema=schema)
            assert [item["item_id"] for item in pending] == [str(community.id)]
            retry_outcome = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output=report,
                embedder=embedder,
                schema=schema,
            )
            assert retry_outcome["status"] == "applied"
        finally:
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_failed_description_embedding_leaves_the_item_retryable(
        self,
    ) -> None:
        """An embedding failure fails the summary and keeps the entity pending."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )

        class _FlakyEmbedder(_FixedEmbedder):
            def __init__(self) -> None:
                self.calls = 0

            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("embedding unavailable")
                return await super().embed(texts)

        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            items = await list_pending_descriptions(store, limit=10)
            embedder = _FlakyEmbedder()
            failed_attempt = await apply_description_summary(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"description": "Acme builds things"},
                embedder=embedder,
            )
            assert failed_attempt["status"] == "failed"
            assert len(await list_pending_descriptions(store, limit=10)) == 1
            retry_outcome = await apply_description_summary(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"description": "Acme builds things"},
                embedder=embedder,
            )
            assert retry_outcome["status"] == "applied"
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_graph_lists_match_work_with_remaining_count(self) -> None:
        """A pending batch lists one page of pairs and counts the rest."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        ada = Entity(id=uuid4(), label=label, name="Ada")
        grace = Entity(id=uuid4(), label=label, name="Grace")
        linus = Entity(id=uuid4(), label=label, name="Linus")
        try:
            await store.upsert_nodes(
                label,
                [ada.to_node_record(), grace.to_node_record(), linus.to_node_record()],
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=ada.id, entity_b_id=grace.id, similarity=0.9
                    ),
                    UnverifiedPair(
                        entity_a_id=ada.id, entity_b_id=linus.id, similarity=0.8
                    ),
                ],
            )
            graph = Graph(
                schema=schema,
                graph_store=store,
                embedder=_FixedEmbedder(),
                extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            )
            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=1
            )
            assert len(batch.items) == 1
            assert batch.remaining == 1
            assert batch.instructions
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    async def test_stale_graph_refuses_client_match_verdict(self) -> None:
        """A replaced schema prevents a client verdict from writing a match."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            ada = Entity(id=uuid4(), label=label, name="Ada")
            grace = Entity(id=uuid4(), label=label, name="Grace")
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=_FixedEmbedder(),
                extractor=_KeywordExtractor({}),
                extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            )
            await store.upsert_nodes(
                label, [ada.to_node_record(), grace.to_node_record()]
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=ada.id, entity_b_id=grace.id, similarity=0.9
                    )
                ],
            )
            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=5
            )
            item = batch.items[0]
            await Graph.open(
                schema=_schema(label + "_changed"),
                graph_store=store,
                embedder=_FixedEmbedder(),
                extractor=_KeywordExtractor({}),
                extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
                replace_schema=True,
            )
            with pytest.raises(StaleSchemaError):
                await graph.submit_work_results(
                    PendingWorkKind.MATCH_VERIFICATION,
                    [
                        WorkResult(
                            item_id=item.item_id,
                            content_version=item.content_version,
                            output={"verdict": "match", "reasoning": "same person"},
                        )
                    ],
                )
            rows = await store.execute_read(
                "MATCH (a)-[m:MATCHES]->(b) WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN count(m) AS matches",
                {"ids": [str(ada.id), str(grace.id)]},
            )
            assert rows[0]["matches"] == 0

    async def test_graph_applies_a_client_match_verdict(self) -> None:
        """A submitted verdict is applied through the graph and counted once."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        ada = Entity(id=uuid4(), label=label, name="Ada")
        grace = Entity(id=uuid4(), label=label, name="Grace")
        linus = Entity(id=uuid4(), label=label, name="Linus")
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        await vector_store.ensure_collection(
            VectorKind.RESOLVED_ENTITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
        try:
            await store.upsert_nodes(
                label,
                [ada.to_node_record(), grace.to_node_record(), linus.to_node_record()],
            )
            previous = await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=ada.id,
                        entity_b_id=grace.id,
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[ada, grace],
                llm_enabled=False,
            )
            old_resolved = previous.resolved_entities[0]
            await vector_store.upsert(
                VectorKind.RESOLVED_ENTITY,
                [
                    VectorRecord(
                        id=old_resolved.id,
                        vector=[0.5] * FAKE_EMBEDDING_DIMENSIONS,
                        labels=[RESOLVED_ENTITY_LABEL],
                        text=old_resolved.name,
                    )
                ],
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=ada.id, entity_b_id=linus.id, similarity=0.9
                    )
                ],
            )
            graph = Graph(
                schema=schema,
                graph_store=store,
                embedder=_FixedEmbedder(),
                vector_store=vector_store,
                extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            )
            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=5
            )
            item = batch.items[0]
            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={"verdict": "match", "reasoning": "same person"},
                    )
                ],
            )
            assert outcome.accepted == 1
            assert outcome.errors == []
            assert await list_pending_matches(store, limit=10) == []
            rows = await store.execute_read(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids WHERE member_id IN $ids) "
                "RETURN n.id AS id",
                {"ids": [str(ada.id), str(grace.id), str(linus.id)]},
            )
            assert len(rows) == 1
            vector_ids = await vector_store.list_ids(VectorKind.RESOLVED_ENTITY)
            assert old_resolved.id not in vector_ids
            assert {str(vector_id) for vector_id in vector_ids} == {rows[0]["id"]}
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": [str(ada.id), str(grace.id), str(linus.id)]},
            )
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await vector_store.delete_collection(VectorKind.RESOLVED_ENTITY)
            await vector_store.close()
            await store.close()

    async def test_invalid_output_refuses_the_whole_match_batch(self) -> None:
        """One invalid verdict refuses the batch, and no pair is checked."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        ada = Entity(id=uuid4(), label=label, name="Ada")
        grace = Entity(id=uuid4(), label=label, name="Grace")
        linus = Entity(id=uuid4(), label=label, name="Linus")
        try:
            await store.upsert_nodes(
                label,
                [ada.to_node_record(), grace.to_node_record(), linus.to_node_record()],
            )
            await store_unverified_matches(
                store,
                [
                    UnverifiedPair(
                        entity_a_id=ada.id, entity_b_id=grace.id, similarity=0.9
                    ),
                    UnverifiedPair(
                        entity_a_id=ada.id, entity_b_id=linus.id, similarity=0.8
                    ),
                ],
            )
            graph = Graph(
                schema=schema,
                graph_store=store,
                embedder=_FixedEmbedder(),
                extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            )
            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=5
            )
            valid, invalid = batch.items
            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=valid.item_id,
                        content_version=valid.content_version,
                        output={"verdict": "no_match", "reasoning": "two people"},
                    ),
                    WorkResult(
                        item_id=invalid.item_id,
                        content_version=invalid.content_version,
                        output={"verdict": "maybe"},
                    ),
                ],
            )
            assert outcome.accepted == 0
            assert [error.item_id for error in outcome.errors] == [invalid.item_id]
            assert len(await list_pending_matches(store, limit=10)) == 2
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.close()

    async def test_graph_applies_a_client_description_summary(self) -> None:
        """A submitted summary is applied through the graph for a joined entity."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            graph = Graph(
                schema=schema,
                graph_store=store,
                embedder=_FixedEmbedder(),
                extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            )
            batch = await graph.list_pending_work(
                PendingWorkKind.DESCRIPTION_MERGE, limit=10
            )
            item = batch.items[0]
            outcome = await graph.submit_work_results(
                PendingWorkKind.DESCRIPTION_MERGE,
                [
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={"description": "Acme builds things"},
                    )
                ],
            )
            assert outcome.accepted == 1
            assert outcome.errors == []
            assert await list_pending_descriptions(store, limit=10) == []
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_applied_report_reaches_the_external_vector_store(self) -> None:
        """A client report is also written to the external community vectors."""
        store = build_test_store()
        await store.connect()
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        await vector_store.ensure_collection(
            VectorKind.COMMUNITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
        sync = VectorSync(
            store=vector_store, embedder=_FixedEmbedder(), graph_store=store
        )
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
            embedding=[0.9] * FAKE_EMBEDDING_DIMENSIONS,
        )
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            outcome = await apply_community_report(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={
                    "title": "A new report",
                    "summary": "Ada works here",
                    "rating": 5.0,
                    "rating_explanation": "small group",
                    "findings": [],
                },
                embedder=_FixedEmbedder(),
                schema=schema,
                vector_sync=sync,
            )
            assert outcome["status"] == "applied"
            hits = await vector_store.search(
                VectorKind.COMMUNITY, [0.25] * FAKE_EMBEDDING_DIMENSIONS, limit=10
            )
            assert community.id in [hit.id for hit in hits]
        finally:
            await vector_store.delete_collection(VectorKind.COMMUNITY)
            await vector_store.close()
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_applied_description_reaches_the_external_vector_store(
        self,
    ) -> None:
        """A client summary is also written to the external entity vectors."""
        store = build_test_store()
        await store.connect()
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        await vector_store.ensure_collection(
            VectorKind.ENTITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
        sync = VectorSync(
            store=vector_store, embedder=_FixedEmbedder(), graph_store=store
        )
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            items = await list_pending_descriptions(store, limit=10)
            outcome = await apply_description_summary(
                store,
                item_id=items[0]["item_id"],
                content_version=items[0]["content_version"],
                output={"description": "Acme builds things"},
                embedder=_FixedEmbedder(),
                vector_sync=sync,
            )
            assert outcome["status"] == "applied"
            hits = await vector_store.search(
                VectorKind.ENTITY, [0.25] * FAKE_EMBEDDING_DIMENSIONS, limit=10
            )
            assert entity.id in [hit.id for hit in hits]
        finally:
            await vector_store.delete_collection(VectorKind.ENTITY)
            await vector_store.close()
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_retried_description_summary_syncs_the_external_vector(
        self,
    ) -> None:
        """A retry after a failed vector sync repairs the external entity vector."""
        store = build_test_store()
        await store.connect()
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        await vector_store.ensure_collection(
            VectorKind.ENTITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
        sync = VectorSync(
            store=vector_store, embedder=_FixedEmbedder(), graph_store=store
        )
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        entity = Entity(
            id=uuid4(),
            label=label,
            name="Acme",
            properties={"description": "first | second"},
            description_sources=["first", "second"],
            description_state="pending",
        )
        try:
            await store.upsert_nodes(label, [entity.to_node_record()])
            items = await list_pending_descriptions(store, limit=10)
            apply_kwargs = {
                "item_id": items[0]["item_id"],
                "content_version": items[0]["content_version"],
                "output": {"description": "Acme builds things"},
                "embedder": _FixedEmbedder(),
                "vector_sync": sync,
            }
            vector_store.fail_next_upsert = True
            with pytest.raises(RuntimeError, match="external vector sync failed"):
                await apply_description_summary(store, **apply_kwargs)

            retry = await apply_description_summary(store, **apply_kwargs)

            assert retry["status"] == "unchanged"
            hits = await vector_store.search(
                VectorKind.ENTITY, [0.25] * FAKE_EMBEDDING_DIMENSIONS, limit=10
            )
            assert entity.id in [hit.id for hit in hits]
        finally:
            await vector_store.delete_collection(VectorKind.ENTITY)
            await vector_store.close()
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_retried_community_report_syncs_the_external_vector(self) -> None:
        """A retry after a failed vector sync repairs the external community vector."""
        store = build_test_store()
        await store.connect()
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        await vector_store.ensure_collection(
            VectorKind.COMMUNITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
        sync = VectorSync(
            store=vector_store, embedder=_FixedEmbedder(), graph_store=store
        )
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        member = Entity(id=uuid4(), label=label, name="Ada")
        community = Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[member.id],
            internal_weight=7.0,
            report_source="pending",
            embedding=[0.9] * FAKE_EMBEDDING_DIMENSIONS,
        )
        try:
            await store.upsert_nodes(label, [member.to_node_record()])
            await store.upsert_nodes(COMMUNITY_LABEL, [community.to_node_record()])
            items = await list_pending_communities(store, limit=8, schema=schema)
            apply_kwargs = {
                "item_id": items[0]["item_id"],
                "content_version": items[0]["content_version"],
                "output": {
                    "title": "A new report",
                    "summary": "Ada works here",
                    "rating": 5.0,
                    "rating_explanation": "small group",
                    "findings": [],
                },
                "embedder": _FixedEmbedder(),
                "schema": schema,
                "vector_sync": sync,
            }
            vector_store.fail_next_upsert = True
            with pytest.raises(RuntimeError, match="external vector sync failed"):
                await apply_community_report(store, **apply_kwargs)

            retry = await apply_community_report(store, **apply_kwargs)

            assert retry["status"] == "unchanged"
            hits = await vector_store.search(
                VectorKind.COMMUNITY, [0.25] * FAKE_EMBEDDING_DIMENSIONS, limit=10
            )
            assert community.id in [hit.id for hit in hits]
        finally:
            await vector_store.delete_collection(VectorKind.COMMUNITY)
            await vector_store.close()
            await store.execute_write(f"MATCH (n:{COMMUNITY_LABEL}) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_client_mode_consolidate_skips_the_summarization_llm(
        self, monkeypatch
    ) -> None:
        """Client-mode consolidation joins conflicting descriptions without a model."""
        store = build_test_store()
        await store.connect()
        llm_calls: list[str] = []

        def _fail_if_called() -> None:
            llm_calls.append("summarize")
            raise RuntimeError("the server LLM must not be called in client mode")

        monkeypatch.setattr(
            extract_module, "load_extraction_llm_settings", _fail_if_called
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_FixedEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
        )
        first = Entity(
            id=uuid4(),
            label="Person",
            name="Acme Industries",
            properties={"description": "first"},
            description_sources=["first"],
            embedding=[0.25] * FAKE_EMBEDDING_DIMENSIONS,
        )
        second = Entity(
            id=uuid4(),
            label="Person",
            name="Acme Industry",
            properties={"description": "second"},
            description_sources=["second"],
            embedding=[0.25] * FAKE_EMBEDDING_DIMENSIONS,
        )
        try:
            await store.upsert_nodes(
                "Person", [first.to_node_record(), second.to_node_record()]
            )

            report = await graph.consolidate(apply=True)

            assert len(report.would_match) == 1
            assert report.applied is True
            assert llm_calls == []
        finally:
            await store.execute_write("MATCH (n:Person) DETACH DELETE n")
            await store.close()

    async def test_client_mode_reevaluate_skips_the_summarization_llm(
        self, monkeypatch
    ) -> None:
        """Client-mode reevaluation joins conflicting descriptions without a model."""
        store = build_test_store()
        await store.connect()
        llm_calls: list[str] = []

        def _fail_if_called() -> None:
            llm_calls.append("summarize")
            raise RuntimeError("the server LLM must not be called in client mode")

        monkeypatch.setattr(
            extract_module, "load_extraction_llm_settings", _fail_if_called
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_FixedEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
        )
        first = Entity(
            id=uuid4(),
            label="Person",
            name="Acme Industries",
            properties={"description": "first"},
            description_sources=["first"],
        )
        second = Entity(
            id=uuid4(),
            label="Person",
            name="Acme Industry",
            properties={"description": "second"},
            description_sources=["second"],
        )
        try:
            await store.upsert_nodes(
                "Person", [first.to_node_record(), second.to_node_record()]
            )

            report = await graph.reevaluate([first.id, second.id])

            assert len(report.matches_added) == 1
            assert llm_calls == []
        finally:
            await store.execute_write("MATCH (n:Person) DETACH DELETE n")
            await store.close()

    async def test_client_mode_consolidate_skips_resolution_llm(
        self, monkeypatch
    ) -> None:
        """Client-mode consolidation does not load server LLM settings."""
        store = build_test_store()
        await store.connect()
        llm_calls: list[str] = []

        def _fail_if_called() -> None:
            llm_calls.append("resolution")
            raise RuntimeError("the server LLM must not be called in client mode")

        monkeypatch.setattr(
            resolver_module, "load_extraction_llm_settings", _fail_if_called
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            max_llm_pairs=5,
        )
        first = Entity(
            id=uuid4(),
            label="Person",
            name="Ada Lovelace",
            embedding=_BAND_VECTORS["Ada Lovelace"],
        )
        second = Entity(
            id=uuid4(),
            label="Person",
            name="Ada Byron",
            embedding=_BAND_VECTORS["Ada Byron"],
        )
        try:
            await store.upsert_nodes(
                "Person", [first.to_node_record(), second.to_node_record()]
            )

            report = await graph.consolidate()

            assert report.would_match == []
            assert llm_calls == []
        finally:
            await store.execute_write("MATCH (n:Person) DETACH DELETE n")
            await store.close()

    async def test_client_mode_reevaluate_skips_resolution_llm(
        self, monkeypatch
    ) -> None:
        """Client-mode reevaluation does not load server LLM settings."""
        store = build_test_store()
        await store.connect()
        llm_calls: list[str] = []

        def _fail_if_called() -> None:
            llm_calls.append("resolution")
            raise RuntimeError("the server LLM must not be called in client mode")

        monkeypatch.setattr(
            resolver_module, "load_extraction_llm_settings", _fail_if_called
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            max_llm_pairs=5,
        )
        first = Entity(id=uuid4(), label="Person", name="Ada Lovelace")
        second = Entity(id=uuid4(), label="Person", name="Ada Byron")
        try:
            await store.upsert_nodes(
                "Person", [first.to_node_record(), second.to_node_record()]
            )

            report = await graph.reevaluate([first.id, second.id])

            assert report.matches_added == []
            assert llm_calls == []
        finally:
            await store.execute_write("MATCH (n:Person) DETACH DELETE n")
            await store.close()

    async def test_client_mode_add_skips_resolution_llm_during_cleanup(
        self, monkeypatch
    ) -> None:
        """Client-mode cleanup leaves ambiguous pairs for client review."""
        store = build_test_store()
        await store.connect()
        llm_calls: list[str] = []

        def _fail_if_called() -> None:
            llm_calls.append("resolution")
            raise RuntimeError("the server LLM must not be called in client mode")

        monkeypatch.setattr(
            resolver_module, "load_extraction_llm_settings", _fail_if_called
        )
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        run = uuid4().hex[:8]
        key = f"enrichment://{run}"
        graph = await Graph.open(
            schema=_schema(label),
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor(
                {"lovelace": (label, "Ada Lovelace"), "byron": (label, "Ada Byron")}
            ),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            max_llm_pairs=5,
        )
        try:
            await graph.add(
                documents=[
                    _document(key, f"Ada Lovelace met Ada Byron. Reference {run}.")
                ]
            )

            assert llm_calls == []
            pending = await list_pending_matches(store, limit=10)
            assert len(pending) == 1
            entities = cast(list[dict[str, str]], pending[0]["input"]["entities"])
            assert sorted(entity["name"] for entity in entities) == [
                "Ada Byron",
                "Ada Lovelace",
            ]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.execute_write(
                "MATCH (c:Chunk) WHERE c.text CONTAINS $run DETACH DELETE c",
                {"run": run},
            )
            await store.execute_write(
                "MATCH (d:Document {document_key: $key}) DETACH DELETE d",
                {"key": key},
            )
            await store.close()

    async def test_client_mode_stores_a_review_band_pair_as_pending_work(self) -> None:
        """Client-mode ingestion stores an undecided pair for a client to check."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        run = uuid4().hex[:8]
        key = f"enrichment://{run}"
        graph = await Graph.open(
            schema=_schema(label),
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor(
                {"lovelace": (label, "Ada Lovelace"), "byron": (label, "Ada Byron")}
            ),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            max_llm_pairs=0,
        )
        try:
            await graph.add(
                documents=[
                    _document(key, f"Ada Lovelace met Ada Byron. Reference {run}.")
                ]
            )
            pending = await list_pending_matches(store, limit=10)
            assert len(pending) == 1
            entities = cast(list[dict[str, str]], pending[0]["input"]["entities"])
            names = sorted(entity["name"] for entity in entities)
            assert names == ["Ada Byron", "Ada Lovelace"]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write("MATCH ()-[u:UNVERIFIED_MATCH]->() DELETE u")
            await store.execute_write(
                "MATCH (c:Chunk) WHERE c.text CONTAINS $run DETACH DELETE c",
                {"run": run},
            )
            await store.execute_write(
                "MATCH (d:Document {document_key: $key}) DETACH DELETE d",
                {"key": key},
            )
            await store.close()

    async def test_client_maintenance_stores_and_reopens_uncertain_pairs(self) -> None:
        """Applied maintenance stores review pairs and reevaluation reopens them."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first = Entity(
            id=uuid4(),
            label=label,
            name="Ada Lovelace",
            embedding=_BAND_VECTORS["Ada Lovelace"],
        )
        second = Entity(
            id=uuid4(),
            label=label,
            name="Ada Byron",
            embedding=_BAND_VECTORS["Ada Byron"],
        )
        graph = await Graph.open(
            schema=schema,
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            max_llm_pairs=0,
        )
        entity_ids = [str(first.id), str(second.id)]
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )

            preview = await graph.consolidate()

            assert preview.applied is False
            assert await list_pending_matches(store, limit=10) == []

            await graph.consolidate(apply=True)
            pending = await list_pending_matches(store, limit=10)
            assert len(pending) == 1
            item = pending[0]
            uncertain = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=item["item_id"],
                        content_version=item["content_version"],
                        output={
                            "verdict": "uncertain",
                            "reasoning": "not enough evidence",
                        },
                    )
                ],
            )
            assert uncertain.accepted == 1
            assert await list_pending_matches(store, limit=10) == []

            await graph.reevaluate([first.id, second.id])

            reopened = await list_pending_matches(store, limit=10)
            assert len(reopened) == 1
            assert reopened[0]["item_id"] == item["item_id"]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (a)-[u:UNVERIFIED_MATCH]->(b) "
                "WHERE a.id IN $ids OR b.id IN $ids DELETE u",
                {"ids": entity_ids},
            )
            await store.execute_write(
                "MATCH (n:ResolvedEntity) "
                "WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": entity_ids},
            )
            await store.close()
