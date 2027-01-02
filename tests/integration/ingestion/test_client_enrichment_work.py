"""Integration tests for client match and report work."""

import asyncio
import importlib.util
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from mcp import Client

from agrag.common.data_models.client_enrichment import ItemOutcome, PendingItem
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.community import COMMUNITY_LABEL, Community
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_schema import (
    UNVERIFIED_MATCH,
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.common.data_models.resolved_entity import BlockSource
from agrag.common.data_models.vector_record import Distance, VectorKind
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.ingestion import name_groups as name_groups_module
from agrag.ingestion.client_work.communities import (
    apply_community_report,
    list_pending_communities,
)
from agrag.ingestion.community import generate_community_reports
from agrag.ingestion.graph import Graph
from agrag.ingestion.match_blocks import write_keep_apart_blocks
from agrag.ingestion.name_groups import apply_group_answer, list_group_items
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import ExtractionSettings
from agrag.ingestion.vector_sync import VectorSync
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from agrag.schema.errors import StaleSchemaError
from agrag.vectordb.base import VectorStore
from tests.integration._backend import build_test_store, isolated_test_store
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration._matching import configure_server_model, join_first_two
from tests.integration.ingestion._name_answers import card_names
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
    "Grace Hopper": [0.0, 1.0, 0.0, 0.0],
    "Grace Murray": [0.0, 0.9, 0.43588989, 0.0],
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


_NAME_VECTORS: dict[str, list[float]] = {
    "Falcon 9": [0.0, 0.0, 1.0, 0.0],
    "Falcon 11": [0.0, 0.0, 1.0, 0.0],
    "agrag_get_task": [1.0, 0.0, 0.0, 0.0],
    "agrag_create_task": [0.96, 0.28, 0.0, 0.0],
}


class _NameEmbedder(Embedder):
    """Embedder with fixed name vectors."""

    model = "names"

    async def dimensions(self) -> int:
        """Return the fixed test dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the fixed vectors, and an unrelated vector for any other text."""
        return [_NAME_VECTORS.get(text, [0.0, 0.0, 0.0, 1.0]) for text in texts]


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


async def _open_band_graph(
    store: GraphStore, label: str, *, vector_store: VectorStore | None = None
) -> Graph:
    """Open a client-mode graph whose keywords name two band pairs."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=_BandEmbedder(),
        vector_store=vector_store,
        extractor=_KeywordExtractor(
            {
                "lovelace": (label, "Ada Lovelace"),
                "byron": (label, "Ada Byron"),
                "hopper": (label, "Grace Hopper"),
                "murray": (label, "Grace Murray"),
            }
        ),
        extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
    )


async def _create_band_match(
    store: GraphStore, label: str, schema: GraphSchema
) -> None:
    """Write an active match between the two Ada names of a band question."""
    rows = await store.execute_read(
        f"MATCH (n:{label}) RETURN n.id AS id ORDER BY n.name"
    )
    members = list(
        (await load_entities(store, [UUID(str(row["id"])) for row in rows])).values()
    )
    await write_matches_and_rebuild(
        [
            MatchDecision(
                entity_a_id=members[0].id,
                entity_b_id=members[1].id,
                comparator="test",
                decided_at=datetime.now(UTC),
            )
        ],
        graph_store=store,
        schema=schema,
        members=members,
    )


async def _group_items(store: GraphStore, label: str) -> list[PendingItem]:
    """Return the listed questions about similar names, without a page limit."""
    items, _ = await list_group_items(
        store, limit=10, max_chars=10**6, schema=_schema(label)
    )
    return items


async def _question_surface(
    store: GraphStore, label: str, vector_store: VectorStore
) -> dict[str, Any]:
    """Return the nodes, questions, edges and vectors that a listing could change."""
    nodes = await store.execute_read(
        f"MATCH (n:{label}) RETURN n.id AS id, n.match_searched AS searched "
        "ORDER BY n.id"
    )
    questions = await store.execute_read(
        f"MATCH (a:{label})-[u:{UNVERIFIED_MATCH}]->(b:{label}) "
        "RETURN u.id AS id, u.state AS state ORDER BY u.id"
    )
    edges = await store.execute_read("MATCH ()-[r]->() RETURN count(r) AS edges")
    return {
        "nodes": nodes,
        "questions": questions,
        "edges": edges,
        "entity_vectors": await vector_store.list_ids(VectorKind.ENTITY),
    }


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestClientEnrichmentWork:
    """Client work is stored, listed, applied and guarded on a real store."""

    async def test_similar_names_become_questions_and_never_match_alone(
        self,
    ) -> None:
        """Only names that are not ruled out are asked, and none match alone."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = ["Falcon 9", "Falcon 11", "agrag_get_task", "agrag_create_task"]
            graph = await Graph.open(
                schema=_schema(label),
                graph_store=store,
                embedder=_NameEmbedder(),
                extractor=_KeywordExtractor(
                    {f"k{index}": (label, name) for index, name in enumerate(names)}
                ),
                extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            )

            await graph.add(documents=[_document("names", "k0 k1 k2 k3")])

            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=10
            )
            assert [card_names(item) for item in batch.items] == [
                {"agrag_create_task", "agrag_get_task"}
            ]
            rows = await store.execute_read(
                f"MATCH (a:{label})-[m:MATCHES]->(b:{label}) "
                "RETURN count(m) AS matches",
                {},
            )
            assert rows[0]["matches"] == 0

    async def test_listing_through_library_and_mcp_writes_nothing(self) -> None:
        """Listing leaves unasked questions unasked until a later commit asks them."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            vector_store = FakeVectorStore()
            graph = await Graph.open(
                schema=_schema(label),
                graph_store=store,
                embedder=_NameEmbedder(),
                vector_store=vector_store,
                extractor=_KeywordExtractor(
                    {
                        "k0": (label, "Falcon 9"),
                        "k1": (label, "Falcon 11"),
                        "k2": (label, "agrag_get_task"),
                        "k3": (label, "agrag_create_task"),
                        "k4": (label, "Zed Quinn"),
                    }
                ),
                extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            )
            with patch(
                "agrag.ingestion._job_cleanup.advance_matching",
                new=AsyncMock(return_value=[]),
            ):
                await graph.add(documents=[_document("names", "k0 k1 k2 k3")])
            before = await _question_surface(store, label, vector_store)

            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=10
            )
            assert batch.items == []

            server = build_server(
                store,
                _NameEmbedder(),
                McpServerSettings(),
                vector_store=vector_store,
            )
            async with Client(server) as client:
                result = await client.call_tool(
                    "agrag_list_pending_work", {"kind": "match_verification"}
                )
            assert result.is_error is False
            assert result.structured_content["items"] == []

            assert await _question_surface(store, label, vector_store) == before

            await graph.add(documents=[_document("later", "k4")])
            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=10
            )
            assert [card_names(item) for item in batch.items] == [
                {"agrag_create_task", "agrag_get_task"}
            ]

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
        """A listed community has its summaries and is gone once replaced."""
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
            summaries = cast(list[object], items[0]["input"]["entity_summaries"])
            assert any("Ada" in str(summary) for summary in summaries)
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

    @pytest.mark.parametrize("groups", [[[1, 2]], [[1], [2]]], ids=["match", "none"])
    async def test_answer_is_stale_when_names_change_before_its_write(
        self, groups: list[list[int]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A question whose entity changes after it is listed takes no answer."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (await _group_items(store, label))[0]
            reached = asyncio.Event()
            release = asyncio.Event()
            original_match_write = name_groups_module.write_matches_and_rebuild
            original_run_in_transaction = store.run_in_transaction

            async def pause_match_write(*args: Any, **kwargs: Any) -> Any:
                reached.set()
                await release.wait()
                return await original_match_write(*args, **kwargs)

            async def pause_transaction(work: Any) -> Any:
                reached.set()
                await release.wait()
                return await original_run_in_transaction(work)

            if len(groups) == 1:
                monkeypatch.setattr(
                    name_groups_module, "write_matches_and_rebuild", pause_match_write
                )
            else:
                monkeypatch.setattr(store, "run_in_transaction", pause_transaction)
            try:
                async with asyncio.timeout(20):
                    answer = asyncio.create_task(
                        apply_group_answer(
                            store,
                            item_id=item["item_id"],
                            content_version_seen=item["content_version"],
                            output={"groups": groups, "uncertain": []},
                            schema=_schema(label),
                        )
                    )
                    await reached.wait()
                    await store.execute_write(
                        f"MATCH (n:{label} {{name: 'Ada Lovelace'}}) "
                        "SET n.name = 'Grace Hopper'"
                    )
                    release.set()
                    outcome = await answer
            finally:
                release.set()

            assert outcome["status"].value == "stale"
            rows = await store.execute_read(
                f"MATCH (a:{label})-[r]->(b:{label}) "
                "WHERE type(r) IN ['MATCHES', 'KEEP_APART'] "
                "RETURN count(r) AS written"
            )
            assert rows[0]["written"] == 0
            assert len(await _group_items(store, label)) == 1

    async def test_none_answer_is_stale_when_a_match_appears_before_its_write(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A match created while a none answer waits makes that answer stale."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (await _group_items(store, label))[0]
            reached, release = asyncio.Event(), asyncio.Event()
            original_transaction = store.run_in_transaction

            async def pause_close(work: Any) -> Any:
                if not reached.is_set():
                    reached.set()
                    await release.wait()
                return await original_transaction(work)

            monkeypatch.setattr(store, "run_in_transaction", pause_close)
            try:
                async with asyncio.timeout(20):
                    answer = asyncio.create_task(
                        apply_group_answer(
                            store,
                            item_id=item["item_id"],
                            content_version_seen=item["content_version"],
                            output={"groups": [[1], [2]], "uncertain": []},
                            schema=schema,
                        )
                    )
                    await reached.wait()
                    await _create_band_match(store, label, schema)
                    release.set()
                    outcome = await answer
            finally:
                release.set()

            assert outcome["status"].value == "stale"
            rows = await store.execute_read(
                f"MATCH (a:{label})-[r]->(b:{label}) "
                "WHERE type(r) IN ['MATCHES', 'KEEP_APART'] "
                "RETURN type(r) AS kind"
            )
            assert [row["kind"] for row in rows] == ["MATCHES"]
            assert await _group_items(store, label) == []

    @pytest.mark.parametrize(
        "paused_groups",
        [[[1, 2]], [[1], [2]]],
        ids=["match_paused", "none_paused"],
    )
    async def test_concurrent_match_and_none_write_only_one_answer(  # noqa: PLR0915
        self, paused_groups: list[list[int]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Concurrent answers serialize their graph write and pair close."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (await _group_items(store, label))[0]
            entered_write = asyncio.Event()
            release_write = asyncio.Event()
            original_match_write = name_groups_module.write_matches_and_rebuild
            original_transaction = store.run_in_transaction

            async def pause_match_write(*args: Any, **kwargs: Any) -> Any:
                entered_write.set()
                await release_write.wait()
                return await original_match_write(*args, **kwargs)

            async def pause_close(work: Any) -> Any:
                if not entered_write.is_set():
                    entered_write.set()
                    await release_write.wait()
                return await original_transaction(work)

            if len(paused_groups) == 1:
                monkeypatch.setattr(
                    name_groups_module, "write_matches_and_rebuild", pause_match_write
                )
                early_groups = [[1], [2]]
            else:
                monkeypatch.setattr(store, "run_in_transaction", pause_close)
                early_groups = [[1, 2]]

            async def submit(groups: list[list[int]]) -> ItemOutcome:
                return await apply_group_answer(
                    store,
                    item_id=item["item_id"],
                    content_version_seen=item["content_version"],
                    output={"groups": groups, "uncertain": []},
                    schema=schema,
                )

            try:
                async with asyncio.timeout(20):
                    delayed = asyncio.create_task(submit(paused_groups))
                    await entered_write.wait()
                    early = await submit(early_groups)
                    release_write.set()
                    late = await delayed
            finally:
                release_write.set()

            assert early["status"].value == "applied"
            assert late["status"].value == "stale"
            rows = await store.execute_read(
                f"MATCH (a:{label})-[m:MATCHES]->(b:{label}) RETURN count(m) AS matches"
            )
            assert rows[0]["matches"] == (1 if early_groups == [[1, 2]] else 0)

    async def test_answer_for_a_pair_kept_apart_writes_no_edge(self) -> None:
        """An answer that arrives after a keep apart block changes nothing."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            ids = await store.execute_read(
                f"MATCH (n:{label}) RETURN n.id AS id ORDER BY n.name"
            )
            item = (await _group_items(store, label))[0]
            pair = (UUID(str(ids[0]["id"])), UUID(str(ids[1]["id"])))

            async def block(transaction: GraphStoreTransaction) -> None:
                await write_keep_apart_blocks(
                    transaction,
                    [pair],
                    block_source=BlockSource.MODEL,
                )

            await store.run_in_transaction(block)

            outcome = await apply_group_answer(
                store,
                item_id=item["item_id"],
                content_version_seen=item["content_version"],
                output={"groups": [[1, 2]], "uncertain": []},
                schema=schema,
            )

            assert outcome["status"] == "unchanged"
            rows = await store.execute_read(
                f"MATCH (a:{label})-[m:MATCHES]->(b:{label}) RETURN count(m) AS matches"
            )
            assert rows[0]["matches"] == 0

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

    async def test_graph_lists_match_work_with_remaining_count(self) -> None:
        """A pending batch lists one page of questions and counts the rest."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open_band_graph(store, label)
            await graph.add(
                documents=[_document("bands", "lovelace byron hopper murray")]
            )

            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=1
            )

            assert len(batch.items) == 1
            assert batch.remaining == 1
            assert batch.instructions

    async def test_stale_graph_refuses_client_match_answer(self) -> None:
        """A replaced schema prevents a client answer from writing a match."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=5
            )
            item = batch.items[0]
            await Graph.open(
                schema=_schema(label + "_changed"),
                graph_store=store,
                embedder=_BandEmbedder(),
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
                            output={"groups": [[1, 2]], "uncertain": []},
                        )
                    ],
                )
            rows = await store.execute_read(
                f"MATCH (a:{label})-[m:MATCHES]->(b:{label}) RETURN count(m) AS matches"
            )
            assert rows[0]["matches"] == 0

    async def test_graph_applies_a_client_match_answer(self) -> None:
        """A submitted answer is applied through the graph and counted once."""
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        try:
            async with isolated_test_store() as (store, _):
                label = validate_identifier(f"Person_{uuid4().hex[:8]}")
                graph = await _open_band_graph(store, label, vector_store=vector_store)
                await graph.add(documents=[_document("band", "lovelace byron")])
                item = (
                    await graph.list_pending_work(
                        PendingWorkKind.MATCH_VERIFICATION, limit=5
                    )
                ).items[0]

                outcome = await graph.submit_work_results(
                    PendingWorkKind.MATCH_VERIFICATION,
                    [
                        WorkResult(
                            item_id=item.item_id,
                            content_version=item.content_version,
                            output={"groups": [[1, 2]], "uncertain": []},
                        )
                    ],
                )

                assert outcome.accepted == 1
                assert outcome.errors == []
                assert await _group_items(store, label) == []
                rows = await store.execute_read(
                    "MATCH (n:ResolvedEntity) RETURN n.id AS id"
                )
                assert len(rows) == 1
        finally:
            await vector_store.close()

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
            first = await apply_community_report(store, **apply_kwargs)

            assert first["status"] == "applied"
            assert [failure.error_type for failure in first["failures"]] == [
                "VectorStoreError"
            ]
            retry = await apply_community_report(store, **apply_kwargs)

            assert retry["status"] == "unchanged"
            assert retry["failures"] == []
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

    async def test_failed_vector_copy_is_named_under_its_report(self) -> None:
        """A failed vector copy is named under its report, and both reports save."""
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        await vector_store.initialize()
        await vector_store.ensure_collection(
            VectorKind.COMMUNITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
        report = {
            "title": "A report",
            "summary": "Ada and Grace work here",
            "rating": 5.0,
            "rating_explanation": "small group",
            "findings": [],
        }
        try:
            async with isolated_test_store() as (store, _):
                label = validate_identifier(f"Person_{uuid4().hex[:8]}")
                graph = await Graph.open(
                    schema=_schema(label),
                    graph_store=store,
                    embedder=_FixedEmbedder(),
                    vector_store=vector_store,
                    extractor=_KeywordExtractor({}),
                    extraction_settings=ExtractionSettings(
                        mode="gliner", client_work=True
                    ),
                )
                members = [
                    Entity(id=uuid4(), label=label, name=name)
                    for name in ("Ada", "Grace")
                ]
                communities = [
                    Community(
                        id=uuid4(),
                        title="",
                        summary="",
                        rating=0.0,
                        rating_explanation="",
                        member_ids=[member.id],
                        internal_weight=7.0,
                        report_source="pending",
                    )
                    for member in members
                ]
                await store.upsert_nodes(
                    label, [member.to_node_record() for member in members]
                )
                await store.upsert_nodes(
                    COMMUNITY_LABEL,
                    [community.to_node_record() for community in communities],
                )
                items = (
                    await graph.list_pending_work(
                        PendingWorkKind.COMMUNITY_REPORT, limit=8
                    )
                ).items

                vector_store.fail_next_upsert = True
                outcome = await graph.submit_work_results(
                    PendingWorkKind.COMMUNITY_REPORT,
                    [
                        WorkResult(
                            item_id=item.item_id,
                            content_version=item.content_version,
                            output=report,
                        )
                        for item in items
                    ],
                )

                assert outcome.accepted == 2
                assert outcome.errors == []
                assert [
                    failure.item_id for failure in outcome.post_commit_failures
                ] == [items[0].item_id]
                remaining = await graph.list_pending_work(
                    PendingWorkKind.COMMUNITY_REPORT, limit=8
                )
                assert remaining.items == []
        finally:
            await vector_store.delete_collection(VectorKind.COMMUNITY)
            await vector_store.close()

    async def test_failed_step_after_a_submission_has_no_item_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failure after the whole submission is reported without an item id."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (
                await graph.list_pending_work(
                    PendingWorkKind.MATCH_VERIFICATION, limit=5
                )
            ).items[0]

            async def _fail_settling(*args: object, **kwargs: object) -> None:
                raise RuntimeError("settling unavailable")

            monkeypatch.setattr(
                "agrag.ingestion._resolution_maintenance.close_settled_pairs",
                _fail_settling,
            )
            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={"groups": [[1, 2]], "uncertain": []},
                    )
                ],
            )

            assert outcome.accepted == 1
            assert [
                (failure.item_id, failure.failure.error_message)
                for failure in outcome.post_commit_failures
            ] == [(None, "settling unavailable")]

    async def test_client_mode_consolidate_skips_the_server_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Client-mode consolidation leaves a near-identical name to the client."""
        store = build_test_store()
        await store.connect()
        model = configure_server_model(monkeypatch, join_first_two)
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_FixedEmbedder(),
            extractor=_KeywordExtractor(
                {
                    "k0": ("Person", "Acme Industries"),
                    "k1": ("Person", "Industries Acme"),
                }
            ),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
        )
        try:
            for key in ("k0", "k1"):
                await graph.add(documents=[_document(f"consolidate-{key}", key)])

            report = await graph.consolidate(apply=True)

            assert report.would_match == []
            assert report.applied is False
            assert report.questions_pending == 1
            assert model.asked == []
        finally:
            await store.close()

    async def test_client_mode_reevaluate_skips_the_server_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Client-mode reevaluation leaves two similar names to the client."""
        store = build_test_store()
        await store.connect()
        model = configure_server_model(monkeypatch, join_first_two)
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
        )
        second = Entity(
            id=uuid4(),
            label="Person",
            name="Industries Acme",
            properties={"description": "second"},
        )
        try:
            await store.upsert_nodes(
                "Person", [first.to_node_record(), second.to_node_record()]
            )

            report = await graph.reevaluate([first.id, second.id])

            assert report.matches_added == []
            assert report.questions_pending == 1
            assert model.asked == []
            dry_run = await graph.consolidate(apply=False)
            assert dry_run.questions_pending == 1
            applied = await graph.consolidate(apply=True)
            assert applied.questions_pending == 1
        finally:
            await store.execute_write("MATCH (n:Person) DETACH DELETE n")
            await store.close()

    async def test_client_mode_add_skips_resolution_llm_during_cleanup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Client-mode cleanup leaves ambiguous pairs for client review."""
        store = build_test_store()
        await store.connect()
        model = configure_server_model(monkeypatch, join_first_two)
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
        )
        try:
            await graph.add(
                documents=[
                    _document(key, f"Ada Lovelace met Ada Byron. Reference {run}.")
                ]
            )

            assert model.asked == []
            pending = await _group_items(store, label)
            assert len(pending) == 1
            cards = cast(list[dict[str, object]], pending[0]["input"]["mentions"])
            assert sorted(str(card["name"]) for card in cards) == [
                "Ada Byron",
                "Ada Lovelace",
            ]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (c:Chunk) WHERE c.text CONTAINS $run DETACH DELETE c",
                {"run": run},
            )
            await store.execute_write(
                "MATCH (d:Document {document_key: $key}) DETACH DELETE d",
                {"key": key},
            )
            await store.close()
