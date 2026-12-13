"""Integration tests for client match and report work."""

import asyncio
import importlib.util
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.client_enrichment import ItemOutcome
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.community import COMMUNITY_LABEL, Community
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.vector_record import Distance, VectorKind
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.ingestion import extract as extract_module
from agrag.ingestion import match_questions as match_questions_module
from agrag.ingestion.client_work import matches as matches_module
from agrag.ingestion.client_work.communities import (
    apply_community_report,
    list_pending_communities,
)
from agrag.ingestion.client_work.matches import (
    apply_match_answer,
    list_pending_matches,
)
from agrag.ingestion.community import generate_community_reports
from agrag.ingestion.graph import Graph
from agrag.ingestion.match_blocks import write_model_blocks
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import ExtractionSettings
from agrag.ingestion.vector_sync import VectorSync
from agrag.schema.errors import StaleSchemaError
from agrag.vectordb.base import VectorStore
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
            assert [
                sorted(
                    [
                        str(cast(dict[str, object], item.input["entity"])["name"]),
                        *(
                            str(candidate["name"])
                            for candidate in cast(
                                list[dict[str, object]], item.input["candidates"]
                            )
                        ),
                    ]
                )
                for item in batch.items
            ] == [["agrag_create_task", "agrag_get_task"]]
            rows = await store.execute_read(
                f"MATCH (a:{label})-[m:MATCHES]->(b:{label}) "
                "RETURN count(m) AS matches",
                {},
            )
            assert rows[0]["matches"] == 0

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

    @pytest.mark.parametrize("same", [[1], []], ids=["match", "none"])
    async def test_answer_is_stale_when_names_change_before_its_write(
        self, same: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A question whose entity changes after it is listed takes no answer."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (await list_pending_matches(store, limit=10, schema=_schema(label)))[
                0
            ]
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

            if same:
                monkeypatch.setattr(
                    matches_module, "write_matches_and_rebuild", pause_match_write
                )
            else:
                monkeypatch.setattr(store, "run_in_transaction", pause_transaction)
            try:
                async with asyncio.timeout(20):
                    answer = asyncio.create_task(
                        apply_match_answer(
                            store,
                            item_id=item["item_id"],
                            content_version_seen=item["content_version"],
                            output={"same": same},
                            schema=_schema(label),
                            embedder=_FixedEmbedder(),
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
            assert (
                len(await list_pending_matches(store, limit=10, schema=_schema(label)))
                == 1
            )

    async def test_none_answer_is_stale_when_a_match_appears_before_its_write(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A match created while a none answer waits makes that answer stale."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (await list_pending_matches(store, limit=10, schema=schema))[0]
            reached, release = asyncio.Event(), asyncio.Event()
            original_transaction = store.run_in_transaction

            async def pause_close(work: Any) -> Any:
                if work.__name__ == "close_alone":
                    reached.set()
                    await release.wait()
                return await original_transaction(work)

            monkeypatch.setattr(store, "run_in_transaction", pause_close)
            try:
                async with asyncio.timeout(20):
                    answer = asyncio.create_task(
                        apply_match_answer(
                            store,
                            item_id=item["item_id"],
                            content_version_seen=item["content_version"],
                            output={"same": []},
                            schema=schema,
                            embedder=_FixedEmbedder(),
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
            assert len(await list_pending_matches(store, limit=10, schema=schema)) == 1

    @pytest.mark.parametrize(
        "paused_same", [[1], []], ids=["match_paused", "none_paused"]
    )
    async def test_concurrent_match_and_none_write_only_one_answer(  # noqa: PLR0915
        self, paused_same: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Concurrent answers serialize their graph write and pair close."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            item = (await list_pending_matches(store, limit=10, schema=schema))[0]
            entered_write = asyncio.Event()
            release_write = asyncio.Event()
            original_match_write = matches_module.write_matches_and_rebuild
            original_transaction = store.run_in_transaction

            async def pause_match_write(*args: Any, **kwargs: Any) -> Any:
                entered_write.set()
                await release_write.wait()
                return await original_match_write(*args, **kwargs)

            async def pause_close(work: Any) -> Any:
                if work.__name__ == "close_alone":
                    entered_write.set()
                    await release_write.wait()
                return await original_transaction(work)

            if paused_same:
                monkeypatch.setattr(
                    matches_module, "write_matches_and_rebuild", pause_match_write
                )
                early_same: list[int] = []
            else:
                monkeypatch.setattr(store, "run_in_transaction", pause_close)
                early_same = [1]

            async def submit(same: list[int]) -> ItemOutcome:
                return await apply_match_answer(
                    store,
                    item_id=item["item_id"],
                    content_version_seen=item["content_version"],
                    output={"same": same},
                    schema=schema,
                    embedder=_FixedEmbedder(),
                )

            try:
                async with asyncio.timeout(20):
                    delayed = asyncio.create_task(submit(paused_same))
                    await entered_write.wait()
                    early = await submit(early_same)
                    release_write.set()
                    late = await delayed
            finally:
                release_write.set()

            assert early["status"].value == "applied"
            assert late["status"].value == "stale"
            rows = await store.execute_read(
                f"MATCH (a:{label})-[m:MATCHES]->(b:{label}) RETURN count(m) AS matches"
            )
            assert rows[0]["matches"] == len(early_same)

    async def test_refused_match_is_not_reported_as_applied(self) -> None:
        """A match that keep-apart rules refuse fails and writes no edge."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            schema = _schema(label)
            graph = await _open_band_graph(store, label)
            await graph.add(documents=[_document("band", "lovelace byron")])
            ids = await store.execute_read(
                f"MATCH (n:{label}) RETURN n.id AS id ORDER BY n.name"
            )
            await write_model_blocks(
                store, [(UUID(str(ids[0]["id"])), UUID(str(ids[1]["id"])))]
            )
            item = (await list_pending_matches(store, limit=10, schema=schema))[0]

            outcome = await apply_match_answer(
                store,
                item_id=item["item_id"],
                content_version_seen=item["content_version"],
                output={"same": [1]},
                schema=schema,
                embedder=_FixedEmbedder(),
            )

            assert outcome["status"] == "failed"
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
                            output={"same": [1]},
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
        await vector_store.ensure_collection(
            VectorKind.RESOLVED_ENTITY,
            dimensions=FAKE_EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        )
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
                            output={"same": [1]},
                        )
                    ],
                )

                assert outcome.accepted == 1
                assert outcome.errors == []
                assert (
                    await list_pending_matches(store, limit=10, schema=_schema(label))
                    == []
                )
                rows = await store.execute_read(
                    "MATCH (n:ResolvedEntity) RETURN n.id AS id"
                )
                assert len(rows) == 1
                vector_ids = await vector_store.list_ids(VectorKind.RESOLVED_ENTITY)
                assert {str(vector_id) for vector_id in vector_ids} == {rows[0]["id"]}
        finally:
            await vector_store.delete_collection(VectorKind.RESOLVED_ENTITY)
            await vector_store.close()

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
            embedding=[0.25] * FAKE_EMBEDDING_DIMENSIONS,
        )
        second = Entity(
            id=uuid4(),
            label="Person",
            name="Industries Acme",
            properties={"description": "second"},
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
            match_questions_module, "load_extraction_llm_settings", _fail_if_called
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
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
            match_questions_module, "load_extraction_llm_settings", _fail_if_called
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_BandEmbedder(),
            extractor=_KeywordExtractor({}),
            extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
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
            match_questions_module, "load_extraction_llm_settings", _fail_if_called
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
        )
        try:
            await graph.add(
                documents=[
                    _document(key, f"Ada Lovelace met Ada Byron. Reference {run}.")
                ]
            )

            assert llm_calls == []
            pending = await list_pending_matches(store, limit=10, schema=_schema(label))
            assert len(pending) == 1
            entity = cast(dict[str, str], pending[0]["input"]["entity"])
            candidates = cast(list[dict[str, str]], pending[0]["input"]["candidates"])
            assert sorted([entity["name"], *(c["name"] for c in candidates)]) == [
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
