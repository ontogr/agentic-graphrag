"""End-to-end entity resolution: the joins and refusals a user sees."""

import hashlib
import importlib.util
import unicodedata
from collections.abc import Sequence
from types import ModuleType
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.extraction import ExtractedEntity, ExtractionResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreFenceError
from agrag.ingestion import _ingest_pipeline, _merge_stage
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.types import ErrorPolicy
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration._matching import (
    configure_server_model,
    join_first_two,
    join_marked,
)


neo4j_missing = importlib.util.find_spec("neo4j") is None


class _SuffixEmbedder(Embedder):
    """Suffix-gated embedder isolating one run on a shared instance.

    Texts carrying this run's suffix share one basis vector; every
    other text shares the orthogonal one. Retrieval therefore ranks
    this run's own entities first, and the similarity tier only ever
    hard-merges within the run: foreign candidates always score 0.0
    and discard. Dimension 4 matches the existing vector indexes.
    """

    model = "suffix"

    def __init__(self, suffix: str) -> None:
        """Remember which suffix marks this run's own mentions."""
        self._suffix = suffix

    async def dimensions(self) -> int:
        """Return a small fixed dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the run vector for own texts, the foreign one otherwise."""
        return [
            [1.0, 0.0, 0.0, 0.0] if self._suffix in text else [0.0, 1.0, 0.0, 0.0]
            for text in texts
        ]


class _ProbeExtractor(Extractor):
    """Extractor emitting configured Person mentions keyed by keyword."""

    def __init__(self, mentions_by_keyword: dict[str, list[str]]) -> None:
        """Remember which names each chunk keyword produces."""
        self._mentions_by_keyword = mentions_by_keyword

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Mention every configured name whose keyword is in the chunk."""
        lowered = chunk.text.lower()
        names = [
            name
            for keyword, names_for_keyword in self._mentions_by_keyword.items()
            if keyword in lowered
            for name in names_for_keyword
        ]
        return ExtractionResult(
            entities=[
                ExtractedEntity(
                    chunk_id=chunk.id,  # type: ignore[arg-type]
                    label="Person",
                    text=name,
                    char_start=0,
                    char_end=len(name),
                )
                for name in names
            ],
            relations=[],
            extractor_name="probe",
        )


def _document(key: str, text: str) -> Document:
    """Build a prose Document carrying an explicit stable key."""
    normalized = unicodedata.normalize("NFKC", text)
    return Document(
        text=normalized,
        title="e2e",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(normalized),
        line_count=normalized.count("\n") + 1,
    )


async def _graph_with_names(
    store: GraphStore, suffix: str, first_name: str, second_name: str
) -> Graph:
    """Open a server-mode graph whose documents mention the two names once each."""
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store,
        embedder=_SuffixEmbedder(suffix),
        extractor=_ProbeExtractor(
            {f"first{suffix}": [first_name], f"second{suffix}": [second_name]}
        ),
        extraction_settings=ExtractionSettings(mode="gliner"),
    )


async def _add_names(
    graph: Graph, suffix: str, first_name: str, second_name: str
) -> None:
    """Add one document per name, so each name has a mention in the graph."""
    await graph.add(
        documents=[_document(f"e2e://{suffix}-one", f"first{suffix} alpha. " * 60)]
    )
    await graph.add(
        documents=[_document(f"e2e://{suffix}-two", f"second{suffix} beta. " * 60)]
    )


async def _person_ids(store: GraphStore, names: list[str]) -> list[str]:
    """Return the ids of the persisted Person entities with the given names."""
    rows = await store.execute_read(
        "MATCH (e:Person) WHERE e.name IN $names RETURN e.id AS id ORDER BY id",
        {"names": names},
    )
    return [str(row["id"]) for row in rows]


async def _remove_names(store: GraphStore, ids: list[str]) -> None:
    """Delete the Person entities and the resolved entities built from them."""
    if not ids:
        return
    await store.execute_write(
        "MATCH (e:Person) WHERE e.id IN $ids DETACH DELETE e", {"ids": ids}
    )
    await store.execute_write(
        "MATCH (node:ResolvedEntity) "
        "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
        "DETACH DELETE node",
        {"ids": ids},
    )


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestEntityResolutionEndToEnd:
    """What joins, and what stays apart, on a real database."""

    @pytest.mark.parametrize(
        ("left", "bridge", "right"),
        [
            ("Vostok 7", "Vostok", "Vostok 9"),
            ("Class of 1837", "Class of '37", "Class of 1937"),
        ],
    )
    async def test_three_adds_do_not_join_names_with_different_numbers(
        self,
        monkeypatch: pytest.MonkeyPatch,
        left: str,
        bridge: str,
        right: str,
    ) -> None:
        """Names with different numbers stay apart even when the model joins them.

        A shortened year such as '37 may join one full year, never both.
        """
        store = build_test_store()
        await store.connect()
        # Long enough that the plain name is a near-identical spelling of each
        # numbered one.
        suffix = "".join(char for char in uuid4().hex if char.isalpha())[:8] * 5
        first, second, third = (
            f"{left} {suffix}",
            f"{bridge} {suffix}",
            f"{right} {suffix}",
        )
        configure_server_model(monkeypatch, join_marked(suffix))
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_SuffixEmbedder(suffix),
            extractor=_ProbeExtractor(
                {"one": [first], "two": [second], "three": [third]}
            ),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        keys = [f"vostok://{suffix}-{index}" for index in ("one", "two", "three")]
        try:
            await graph.add(documents=[_document(keys[0], "one alpha. " * 60)])
            await graph.add(documents=[_document(keys[1], "two beta. " * 60)])
            await graph.add(documents=[_document(keys[2], "three gamma. " * 60)])

            rows = await store.execute_read(
                "MATCH (a:Person)-[match:MATCHES]->(b:Person) "
                "WHERE a.name IN $names AND b.name IN $names "
                "RETURN a.name AS a, b.name AS b, match.active AS active",
                {"names": [first, second, third]},
            )
            pairs = {frozenset((row["a"], row["b"])) for row in rows if row["active"]}
            assert len(pairs) == 1
            assert frozenset((first, third)) not in pairs
        finally:
            await store.execute_write(
                "MATCH (d:Document) WHERE d.document_key IN $keys "
                "OPTIONAL MATCH (d)-[:HAS_PART]->(c:Chunk) DETACH DELETE d, c",
                {"keys": keys},
            )
            await store.execute_write(
                "MATCH (e:Person) WHERE e.name IN $names DETACH DELETE e",
                {"names": [first, second, third]},
            )
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE node",
                {
                    "ids": [
                        str(row["id"])
                        for row in await store.execute_read(
                            "MATCH (e:Person) WHERE e.name IN $names RETURN e.id AS id",
                            {"names": [first, second, third]},
                        )
                    ]
                    or ["none"]
                },
            )
            await store.close()

    @pytest.mark.parametrize(
        ("module", "stage"),
        [
            (_ingest_pipeline, "write_nodes_stage"),
            (_ingest_pipeline, "write_relations_stage"),
            (_merge_stage, "apply_merge"),
            (_ingest_pipeline, "_embed_and_upsert_chunks"),
            (_ingest_pipeline, "_embed_and_upsert_survivors"),
        ],
    )
    async def test_skip_fails_the_document_when_its_job_loses_the_lease(
        self, monkeypatch: pytest.MonkeyPatch, module: ModuleType, stage: str
    ) -> None:
        """A write after recovery claimed the job fails the document under SKIP.

        Recovery claims the job just before one pending stage writes. That
        stage's fenced write must raise out of ``Graph.add`` instead of being
        recorded as a stage failure, because the job can no longer commit.
        """
        store = build_test_store()
        await store.connect()
        suffix = uuid4().hex[:8]
        first, second = f"E2e Quasar {suffix}", f"E2e Quasars {suffix}"
        names = [first, second]
        key = f"e2e://{suffix}-claimed"
        original = getattr(module, stage)
        claimed: list[bool] = []

        async def claim_then_run(*args: object, **kwargs: object) -> object:
            if not claimed:
                claimed.append(True)
                await store.execute_write(
                    "MATCH (job:CutoverJob {document_key: $key}) "
                    "SET job.state = 'rolling_back'",
                    {"key": key},
                )
            return await original(*args, **kwargs)

        monkeypatch.setattr(module, stage, claim_then_run)
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_SuffixEmbedder(suffix),
            extractor=_ProbeExtractor({"batchone": names}),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        try:
            with pytest.raises(GraphStoreFenceError):
                await graph.add(
                    documents=[_document(key, "batchone alpha. " * 60)],
                    error_policy=ErrorPolicy.SKIP,
                )

            jobs = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.state AS s",
                {"key": key},
            )
            assert claimed == [True]
            assert jobs == [{"s": "rolling_back"}]
        finally:
            job_rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.id AS id",
                {"key": key},
            )
            for row in job_rows:
                await store.execute_write(
                    "MATCH ()-[r]->() WHERE r._pending_job_id = $id DELETE r",
                    {"id": row["id"]},
                )
                await store.execute_write(
                    "MATCH (n) WHERE n._pending_job_id = $id DETACH DELETE n",
                    {"id": row["id"]},
                )
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.execute_write(
                "MATCH (e:Person) WHERE e.name IN $names DETACH DELETE e",
                {"names": names},
            )
            await store.close()

    async def test_consolidate_apply_skips_an_undone_pair(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A pair whose match the user undid stays apart after consolidation."""
        store = build_test_store()
        await store.connect()
        suffix = uuid4().hex[:8]
        first_name, second_name = f"E2e Undone {suffix}", f"Undone E2e {suffix}"
        graph = await _graph_with_names(store, suffix, first_name, second_name)
        ids: list[str] = []
        try:
            await _add_names(graph, suffix, first_name, second_name)
            configure_server_model(monkeypatch, join_first_two)
            await graph.consolidate(apply=True)
            ids = await _person_ids(store, [first_name, second_name])
            (match,) = await graph.list_matches(entity_id=UUID(ids[0]))
            await graph.deactivate_match(match.match_id)

            again = await graph.consolidate(apply=True)

            assert again.would_match == []
            rows = await store.execute_read(
                "MATCH (a:Person)-[match:MATCHES]->(b:Person) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN match.active AS active",
                {"ids": ids},
            )
            assert rows == [{"active": False}]
        finally:
            await _remove_names(store, ids)
            await store.close()
