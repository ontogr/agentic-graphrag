"""Crash-recovery integration tests for Cutover Jobs, against real Neo4j.

Each test kills a simulated worker at one of the two points that matter —
after its pending writes but before the atomic commit, and after the commit
but before its cleanup phase finished — then reopens a fresh ``Graph`` on the
same database and asserts the resume hook converges the graph either to
as-if-never-happened or to as-if-completed.

Run against the Docker Compose Neo4j instance from ``docker/docker-compose.ci.yml``
(``make dev-services-up``). The ``skipif`` only guards the missing extra; with
the extra installed the tests expect a reachable Neo4j at the default
``NEO4J_URI``.
"""

import asyncio
import hashlib
import importlib.util
import re
import unicodedata
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio

import agrag.ingestion._ingest as ingest_module
import agrag.ingestion._job_cleanup as job_cleanup_module
import agrag.ingestion.graph as graph_module
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.extraction import (
    ExtractedClaim,
    ExtractedEntity,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.ingestion._document_runs import read_run
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration._matching import configure_server_model, join_marked


neo4j_missing = importlib.util.find_spec("neo4j") is None

_INCOMPLETE_JOB_STATUSES = ["pending", "committed", "cleaning"]


pytestmark = pytest.mark.asyncio(loop_scope="module")


# Names built by ``_grow_component``: a component prefix, a space, then a
# random alphabetic stem and one member letter to avoid numeric conflicts.
_COMPONENT_NAME = re.compile(r"(.+) [a-p]{32}[a-c]")


def _embedding_key(text: str) -> str:
    """Return the component prefix of a generated name, or the text itself."""
    match = _COMPONENT_NAME.fullmatch(text)
    return match.group(1) if match else text


class _FixedEmbedder(Embedder):
    """Deterministic embedder for crash-recovery tests.

    Members of one generated component share a vector. Resolution finds
    persisted candidates by nearest-neighbour search over every Person in
    the shared store, keeping only the top hits, so unrelated hash vectors
    would make a member's match depend on what concurrent tests wrote.
    """

    model = "fixed"

    async def dimensions(self) -> int:
        """Return a small fixed dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return a vector derived from each text's embedding key.

        Equal keys give equal vectors, so each component member is the
        exact nearest match for the others.
        """
        return [
            [byte / 127.5 - 1.0 for byte in hashlib.sha256(key.encode()).digest()[:4]]
            for key in (_embedding_key(text) for text in texts)
        ]


class _KeywordExtractor(Extractor):
    """Extractor emitting one distinctive Person mention per matching chunk."""

    def __init__(self, name: str) -> None:
        """Remember the unique probe name to mention."""
        self._name = name

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Mention the probe person when the chunk carries the keyword."""
        if "crashprobe" not in chunk.text.lower():
            return ExtractionResult(entities=[], relations=[], extractor_name="keyword")
        mention = ExtractedEntity(
            chunk_id=chunk.id,  # type: ignore[arg-type]
            label="Person",
            text=self._name,
            char_start=0,
            char_end=len(self._name),
        )
        return ExtractionResult(
            entities=[mention], relations=[], extractor_name="keyword"
        )


class _NoopExtractor(Extractor):
    """Extractor emitting no entities, for purely additive crash tests."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return no entities or relations for any chunk."""
        return ExtractionResult(entities=[], relations=[], extractor_name="noop")


class _ClaimProbeExtractor(_KeywordExtractor):
    """Keyword extractor that also states one claim about each probe mention."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Mention the probe person and state one claim about it."""
        result = await super().extract(chunk, schema)
        if not result.entities:
            return result
        claim = ExtractedClaim(
            chunk_id=chunk.id,  # type: ignore[arg-type]
            text=f"{self._name} was probed.",
            about_indexes=[0],
            spans=[(0, len(chunk.text))],
        )
        return ExtractionResult(
            entities=result.entities,
            relations=[],
            claims=[claim],
            extractor_name="keyword",
        )


def _content_hash(text: str) -> str:
    """Hash text the same way the inline walk and update() do."""
    return hashlib.sha256(
        unicodedata.normalize("NFKC", text).encode("utf-8")
    ).hexdigest()


def _document(key: str, text: str) -> Document:
    """Build a prose Document carrying an explicit stable key."""
    normalized = unicodedata.normalize("NFKC", text)
    return Document(
        text=normalized,
        title="crash",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=_content_hash(normalized),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(normalized),
        line_count=normalized.count("\n") + 1,
    )


async def _open_graph(
    store: GraphStore, extractor: Extractor, *, lease_ttl_seconds: int = 60
) -> Graph:
    """Open a graph on an already-connected store."""
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store,
        embedder=_FixedEmbedder(),
        extractor=extractor,
        extraction_settings=ExtractionSettings(mode="gliner"),
        cutover_settings=CutoverJobSettings(lease_ttl_seconds=lease_ttl_seconds),
    )


@pytest_asyncio.fixture(loop_scope="module")
async def noop_graph() -> AsyncIterator[tuple[GraphStore, Graph]]:
    """Open a graph with a no-op extractor for one additive crash test.

    The per-case store is cleared before the case starts, so the schema this
    fixture provisions belongs to that case alone.
    """
    store = build_test_store()
    await store.connect()
    try:
        # A lease longer than any test, so recovery cannot pass by waiting it out.
        yield (
            store,
            await _open_graph(store, _NoopExtractor(), lease_ttl_seconds=3600),
        )
    finally:
        await store.close()


def _kill_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a failing pending write abandon its job instead of rolling back.

    A real crash takes the rollback path with it: the process is gone
    before it can undo its own tagged writes, which is exactly the state
    the resume hook exists to clean up.
    """

    async def _no_rollback(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(
        "agrag.ingestion._cutover._rollback",
        _no_rollback,
        raising=True,
    )


def _die_after_pending_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kill the worker once its pending writes have landed."""
    real_ingest = ingest_module.ingest_chunks

    async def _die_after_ingest(*args: object, **kwargs: object) -> object:
        await real_ingest(*args, **kwargs)
        raise RuntimeError("worker died before commit")

    monkeypatch.setattr(ingest_module, "ingest_chunks", _die_after_ingest)


async def _graph_state(store: GraphStore, key: str) -> dict[str, Any]:
    """Return one document's Document and Chunk nodes, plus their HAS_PART edges.

    Scoped to a single document key rather than the whole store: these
    tests run alongside others against the same shared Neo4j instance, so
    an unscoped snapshot would race against unrelated concurrent writes.
    Every test using this helper uses ``_NoopExtractor``, so no entity or
    resolution nodes ever exist for these documents and this scope loses
    no coverage.
    """
    nodes = await store.execute_read(
        "OPTIONAL MATCH (d:Document {document_key: $key}) "
        "OPTIONAL MATCH (d)-[:HAS_PART]->(c:Chunk) "
        "WITH collect(DISTINCT d) + collect(DISTINCT c) AS ns "
        "UNWIND ns AS n WITH DISTINCT n WHERE n IS NOT NULL "
        "RETURN n.id AS id, labels(n) AS labels, properties(n) AS properties "
        "ORDER BY n.id",
        {"key": key},
    )
    relations = await store.execute_read(
        "MATCH (d:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
        "RETURN d.id AS start_id, c.id AS end_id, type(r) AS type, "
        "properties(r) AS properties ORDER BY d.id, c.id",
        {"key": key},
    )
    return {"nodes": nodes, "relations": relations}


async def _tagged_rows(store: GraphStore, job_id: str) -> tuple[int, int]:
    """Return how many nodes and edges carry one job's pending tag."""
    nodes = await store.execute_read(
        "MATCH (n) WHERE n._pending_job_id = $job_id RETURN count(n) AS n",
        {"job_id": job_id},
    )
    relations = await store.execute_read(
        "MATCH ()-[r]->() WHERE r._pending_job_id = $job_id RETURN count(r) AS n",
        {"job_id": job_id},
    )
    return int(nodes[0]["n"]), int(relations[0]["n"])


async def _reopen_until_settled(
    store: GraphStore, key: str, extractor: Extractor
) -> None:
    """Reopen the graph until one document's job and run have settled.

    One open is one recovery attempt. Another worker may claim the job
    first, and a failed attempt leaves the job incomplete under a live
    lease until that lease lapses. A document run that failed in-process
    stays running after its job is rolled back, and only an open resumes
    it, so the job state alone does not settle the document. Each attempt
    ages the lease again, so the loop converges within the timeout.
    """
    async with asyncio.timeout(30):
        while True:
            job_state = await _job_status(store, key)
            if job_state in (None, "done") and not await _run_is_running(store, key):
                return
            await _age_lease(store, key)
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=store,
                embedder=_FixedEmbedder(),
                extractor=extractor,
                extraction_settings=ExtractionSettings(mode="gliner"),
                close_stores_on_error=False,
            )
            await asyncio.sleep(0.5)


async def _reopen(store: GraphStore, extractor: Extractor) -> None:
    """Reopen the graph once on the same connected store.

    The writer that died in this process has released its lease, so one open
    settles its job and resumes the run without waiting for the lease TTL.
    """
    # Fails a hung recovery, with room for a freshly started database.
    async with asyncio.timeout(120):
        await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_FixedEmbedder(),
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="gliner"),
            close_stores_on_error=False,
        )


async def _job_status(store: GraphStore, key: str) -> str | None:
    """Return one document's job status, or None when no job node remains."""
    rows = await store.execute_read(
        "MATCH (job:CutoverJob {document_key: $key}) RETURN job.state AS state",
        {"key": key},
    )
    return str(rows[0]["state"]) if rows else None


async def _run_is_running(store: GraphStore, key: str) -> bool:
    """Return whether one document's run is still running and needs an open."""
    record = await read_run(store, key)
    return record is not None and record.state is DocumentRunState.RUNNING


async def _age_lease(store: GraphStore, key: str) -> None:
    """Push a job's lease into the past, as a dead worker's would be."""
    await store.execute_write(
        "MATCH (job:CutoverJob {document_key: $key}) "
        "SET job.lease_expires_at_ms = timestamp() - 3600000",
        {"key": key},
    )


async def _claim_count(store: GraphStore, chunk_ids: set[str]) -> int:
    """Return how many stored claim nodes name one of the chunks."""
    rows = await store.execute_read(
        "MATCH (c:Claim) WHERE c.chunk_id IN $ids RETURN count(c) AS n",
        {"ids": sorted(chunk_ids)},
    )
    return int(rows[0]["n"])


async def _open_chunk_ids(store: GraphStore, key: str) -> set[str]:
    """Return the ids of the chunks the document's current version holds."""
    rows = await store.execute_read(
        "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
        "WHERE r.invalid_at IS NULL RETURN collect(c.id) AS ids",
        {"key": key},
    )
    return {str(chunk_id) for chunk_id in (rows[0]["ids"] if rows else [])}


async def _probe_count(store: GraphStore, name: str) -> int:
    """Return how many live entities carry one probe name."""
    rows = await store.execute_read(
        "MATCH (e:Person {name: $name}) RETURN count(e) AS n", {"name": name}
    )
    return int(rows[0]["n"])


async def _cleanup(store: GraphStore, key: str, probe_name: str | None) -> None:
    """Delete everything one test's document key could have written."""
    await store.execute_write(
        "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
        {"key": key},
    )
    await store.execute_write(
        "MATCH (d:Document {document_key: $key}) "
        "OPTIONAL MATCH (d)-[:HAS_PART]->(c:Chunk) "
        "DETACH DELETE d, c",
        {"key": key},
    )
    if probe_name is not None:
        await store.execute_write(
            "MATCH (e:Person {name: $name}) DETACH DELETE e",
            {"name": probe_name},
        )
        await store.execute_write(
            "MATCH (a:_MergeAlias {merge_key: $merge_key}) DETACH DELETE a",
            {"merge_key": f"Person:{probe_name.strip().casefold()}"},
        )


_PROBE_TEXT = "crashprobe alpha version one. " * 60
_PLAIN_TEXT = "plain filler version one. " * 60


async def _resolved_member_counts(store: GraphStore, names: list[str]) -> list[int]:
    """Return the member count of every resolved entity the probes belong to."""
    rows = await store.execute_read(
        "MATCH (e:Person)-[:RESOLVED_AS]->(r:ResolvedEntity) "
        "WHERE e.name IN $names "
        "RETURN r.id AS id, count(DISTINCT e) AS members",
        {"names": names},
    )
    return sorted(int(row["members"]) for row in rows)


async def _grow_component(
    prefix: str, *, verb: str, monkeypatch: pytest.MonkeyPatch, crash: bool
) -> dict[str, Any]:
    """Grow a two-member resolved entity with a third document's job.

    Two documents mention names that match, so they share one resolved
    entity. The third job adds a matching mention, by ``add`` or by
    ``update`` of a mention-free document, and so replaces that resolved
    entity with one that has three members.

    Args:
        prefix: The shared name stem. It must differ between scenarios so
            their entities never match each other.
        verb: ``"add"`` or ``"update"``, the call that grows the component.
        monkeypatch: Lets the server's model join the names of this run.
        crash: When true, the third job dies after its commit and before its
            cleanup, and a reopened graph recovers it.

    Returns:
        The resolved-entity member counts after the job (``final``), and for
        a crashed job also before recovery (``before_resume``) and the job
        status after it (``status_after``).
    """
    store = build_test_store()
    await store.connect()
    name_stem = uuid4().hex.translate(str.maketrans("0123456789", "ghijklmnop"))
    names = [f"{prefix} {name_stem}{suffix}" for suffix in "abc"]
    keys = [
        f"crash://{prefix.split(maxsplit=1)[0].lower()}-{i}-{uuid4().hex}"
        for i in range(3)
    ]
    outcome: dict[str, Any] = {}
    configure_server_model(monkeypatch, join_marked(name_stem))
    try:
        for index in range(2):
            graph = await _open_graph(store, _KeywordExtractor(names[index]))
            await graph.add(documents=[_document(keys[index], _PROBE_TEXT)])
        graph = await _open_graph(store, _KeywordExtractor(names[2]))
        if verb == "update":
            await graph.add(documents=[_document(keys[2], _PLAIN_TEXT)])

        async def grow() -> object:
            if verb == "update":
                return await graph.update(keys[2], text=_PROBE_TEXT)
            return await graph.add(documents=[_document(keys[2], _PROBE_TEXT)])

        if not crash:
            await grow()
        else:

            async def _die_in_cleanup(*args: object, **kwargs: object) -> None:
                raise RuntimeError("cleanup died after commit")

            real_finish_job = graph_module.finish_job
            monkeypatch.setattr(graph_module, "finish_job", _die_in_cleanup)
            with pytest.raises(RuntimeError, match="cleanup died after commit"):
                await grow()
            monkeypatch.setattr(graph_module, "finish_job", real_finish_job)
            outcome["before_resume"] = await _resolved_member_counts(store, names)
        # A transient store error during cleanup leaves the job in cleaning
        # for the next open by design, so an uninterrupted run settles the
        # same way a recovered one does before its state is read.
        await _reopen_until_settled(store, keys[2], _KeywordExtractor(names[2]))
        outcome["status_after"] = await _job_status(store, keys[2])
        outcome["final"] = await _resolved_member_counts(store, names)
        return outcome
    finally:
        await store.execute_write(
            "MATCH (e:Person) WHERE e.name IN $names "
            "OPTIONAL MATCH (e)-[:RESOLVED_AS]->(r:ResolvedEntity) DETACH DELETE r",
            {"names": names},
        )
        for key, name in zip(keys, names, strict=True):
            await _cleanup(store, key, name)
        await store.close()


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestCrashBeforeCommit:
    """A worker that dies before its commit leaves nothing behind."""

    async def test_interrupted_add_rolls_back_its_chunk_and_resumes(
        self,
        monkeypatch: pytest.MonkeyPatch,
        noop_graph: tuple[GraphStore, Graph],
    ) -> None:
        """An interrupted add rolls back its open chunk, then the next open resumes it.

        Each chunk of a new document is its own Cutover Job, and the document
        run records which chunks are still to save. The open chunk's writes
        are rolled back, and the run saves the remaining chunks on open. The
        prior document's graph state must not change at any point.
        """
        store, graph = noop_graph
        existing_key = f"crash://kept-{uuid4().hex}"
        crashed_key = f"crash://lost-{uuid4().hex}"
        try:
            await graph.add(
                documents=[_document(existing_key, "crash kept version. " * 60)]
            )
            before = await _graph_state(store, existing_key)

            _kill_recovery(monkeypatch)
            _die_after_pending_writes(monkeypatch)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(
                    documents=[_document(crashed_key, "crash lost version. " * 60)]
                )

            job_rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) "
                "RETURN job.id AS id, job.state AS state",
                {"key": crashed_key},
            )
            assert job_rows and job_rows[0]["state"] == "pending"
            job_id = str(job_rows[0]["id"])
            tagged_nodes, tagged_relations = await _tagged_rows(store, job_id)
            assert tagged_nodes > 0
            assert tagged_relations > 0

            monkeypatch.undo()
            await _reopen(store, _NoopExtractor())

            assert await _tagged_rows(store, job_id) == (0, 0)
            assert await _job_status(store, crashed_key) in (None, "done")
            assert await _open_chunk_ids(store, crashed_key)
            assert await _graph_state(store, existing_key) == before
        finally:
            await _cleanup(store, existing_key, None)
            await _cleanup(store, crashed_key, None)

    async def test_interrupted_update_keeps_the_superseded_version_until_resumed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An interrupted update keeps the current version until the run resumes.

        The job wrote new chunks and a new HAS_PART version, and also wrote
        over the existing Document node. Until the next open, the current
        version must still be the first one. The open rolls the job back and
        resumes the update, which then switches to the new version once. The
        entity the first version mentions predates the update and must survive.
        """
        store = build_test_store()
        await store.connect()
        probe_name = f"Zzxqy Crashprobe {uuid4().hex[:8]}"
        key = f"crash://update-{uuid4().hex}"
        first_text = "crashprobe alpha version one. " * 60
        second_text = "crashprobe beta version two, materially different. " * 60
        try:
            graph = await _open_graph(
                store, _KeywordExtractor(probe_name), lease_ttl_seconds=3600
            )
            first = await graph.add(
                documents=[_document(key, first_text)], return_chunks=True
            )
            current_ids = await _open_chunk_ids(store, key)
            assert current_ids == {str(chunk.id) for chunk in first.chunks}
            assert await _probe_count(store, probe_name) == 1

            _kill_recovery(monkeypatch)
            _die_after_pending_writes(monkeypatch)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.update(key, text=second_text)

            rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.id AS id",
                {"key": key},
            )
            assert rows
            job_id = str(rows[0]["id"])
            assert sum(await _tagged_rows(store, job_id)) > 0

            monkeypatch.undo()
            await _reopen(store, _KeywordExtractor(probe_name))

            assert await _tagged_rows(store, job_id) == (0, 0)
            assert await _job_status(store, key) in (None, "done")
            rows = await store.execute_read(
                "MATCH (d:Document {document_key: $key}) "
                "RETURN count(d) AS n, collect(d.current_content_hash) AS hashes",
                {"key": key},
            )
            assert rows[0]["n"] == 1
            resumed_ids = await _open_chunk_ids(store, key)
            assert resumed_ids
            assert resumed_ids.isdisjoint(current_ids)
            assert await _probe_count(store, probe_name) == 1
        finally:
            await _cleanup(store, key, probe_name)
            await store.close()

    async def test_a_live_lease_is_not_recovered(
        self,
        monkeypatch: pytest.MonkeyPatch,
        noop_graph: tuple[GraphStore, Graph],
    ) -> None:
        """A running worker's job survives another open of the graph.

        A pending job whose lease has not lapsed may belong to a worker that
        is still running, so recovery leaves it alone rather than deleting
        the writes underneath it.
        """
        store, graph = noop_graph
        key = f"crash://live-{uuid4().hex}"
        release = asyncio.Event()
        real_ingest = ingest_module.ingest_chunks

        async def _hold_then_ingest(*args: object, **kwargs: object) -> object:
            await release.wait()
            return await real_ingest(*args, **kwargs)

        monkeypatch.setattr(ingest_module, "ingest_chunks", _hold_then_ingest)
        writer = asyncio.create_task(
            graph.add(documents=[_document(key, "crash live job. " * 60)])
        )
        try:
            async with asyncio.timeout(10):
                while await _job_status(store, key) != "pending":
                    await asyncio.sleep(0.05)
            job_rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.id AS id",
                {"key": key},
            )
            job_id = str(job_rows[0]["id"])

            await _reopen(store, _NoopExtractor())

            assert await _job_status(store, key) == "pending"
            still_running = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.id AS id",
                {"key": key},
            )
            assert str(still_running[0]["id"]) == job_id
        finally:
            release.set()
            await writer
            await _cleanup(store, key, None)


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestCrashAfterCommit:
    """A worker that dies after its commit finishes its cleanup on reopen."""

    async def test_roll_forward_finishes_cleanup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Roll-forward prunes the abandoned snapshot, matching a clean run.

        The commit already made the new version current, so recovery runs the
        cleanup phase the dead worker never reached: the entity the
        superseded version alone mentioned is pruned, and the job reaches its
        terminal state. An uninterrupted run of the same update is the
        control.
        """
        store = build_test_store()
        await store.connect()
        control_probe = f"Zzxqy Crashprobe {uuid4().hex[:8]}"
        crashed_probe = f"Zzxqy Crashprobe {uuid4().hex[:8]}"
        control_key = f"crash://control-{uuid4().hex}"
        crashed_key = f"crash://rollforward-{uuid4().hex}"
        first_text = "crashprobe alpha version one. " * 60
        second_text = "replacement beta version two, materially different. " * 60
        try:
            graph = await _open_graph(store, _KeywordExtractor(control_probe))
            await graph.add(documents=[_document(control_key, first_text)])
            control = await graph.update(control_key, text=second_text)
            assert control.no_op is False

            graph = await _open_graph(store, _KeywordExtractor(crashed_probe))
            await graph.add(documents=[_document(crashed_key, first_text)])

            real_prune = job_cleanup_module.prune_orphaned_entities

            async def _die_in_cleanup(*args: Any, **kwargs: Any) -> None:
                del args, kwargs
                raise RuntimeError("cleanup died after commit")

            monkeypatch.setattr(
                job_cleanup_module, "prune_orphaned_entities", _die_in_cleanup
            )
            with pytest.raises(RuntimeError, match="cleanup died after commit"):
                await graph.update(crashed_key, text=second_text)
            monkeypatch.setattr(
                job_cleanup_module, "prune_orphaned_entities", real_prune
            )

            assert await _job_status(store, crashed_key) == "cleaning"
            assert await _probe_count(store, crashed_probe) == 1

            await _reopen_until_settled(
                store, crashed_key, _KeywordExtractor(crashed_probe)
            )

            assert await _job_status(store, crashed_key) == "done"
            assert await _probe_count(store, crashed_probe) == 0
            assert await _probe_count(store, control_probe) == 0
            assert len(await _open_chunk_ids(store, crashed_key)) == len(
                await _open_chunk_ids(store, control_key)
            )
        finally:
            await _cleanup(store, control_key, control_probe)
            await _cleanup(store, crashed_key, crashed_probe)
            await store.close()

    async def test_interrupted_pruning_keeps_the_rest_of_the_group(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Recovery rebuilds a group whose connecting member was pruned.

        Ann, Mara and Ruth are one group only through Jonah, and Ann and Mara
        also match each other. Jonah's document stops naming Jonah, and the job
        dies once Jonah is gone, before the group is rebuilt. Recovery leaves
        Ann and Mara together, with an embedding, and Ruth alone.
        """
        stem = uuid4().hex.translate(str.maketrans("0123456789", "ghijklmnop"))
        names = [f"{first} {stem}" for first in ("Ann", "Mara", "Ruth", "Jonah")]
        keys = [f"crash://prune-{index}-{stem}" for index in range(4)]
        store = build_test_store()
        await store.connect()
        try:
            for key, name in zip(keys, names, strict=True):
                graph = await _open_graph(store, _KeywordExtractor(name))
                await graph.add(documents=[_document(key, _PROBE_TEXT)])
            rows = await store.execute_read(
                "MATCH (e:Person) WHERE e.name IN $names RETURN e.id AS id, "
                "e.name AS name",
                {"names": names},
            )
            ids = {str(row["name"]): UUID(str(row["id"])) for row in rows}
            ann, mara, ruth, jonah = (ids[name] for name in names)
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first,
                        entity_b_id=second,
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                    for first, second in ((jonah, ann), (jonah, ruth), (ann, mara))
                ],
                graph_store=store,
                schema=DEFAULT_SCHEMA,
                members=list((await load_entities(store, [*ids.values()])).values()),
            )
            assert await _resolved_member_counts(store, names) == [4]

            real_rebuild = job_cleanup_module.rebuild_seeded_components

            async def _die(*args: Any, **kwargs: Any) -> None:
                del args, kwargs
                raise RuntimeError("cleanup died after commit")

            monkeypatch.setattr(job_cleanup_module, "rebuild_seeded_components", _die)
            with pytest.raises(RuntimeError, match="cleanup died after commit"):
                await graph.update(keys[3], text=_PLAIN_TEXT)
            monkeypatch.setattr(
                job_cleanup_module, "rebuild_seeded_components", real_rebuild
            )
            assert await _probe_count(store, names[3]) == 0

            for _ in range(2):
                await _reopen_until_settled(store, keys[3], _NoopExtractor())
                groups = await store.execute_read(
                    "MATCH (r:ResolvedEntity) RETURN r.member_ids AS members, "
                    "r.embedding IS NOT NULL AS embedded",
                    {},
                )
                assert [
                    (sorted(map(str, row["members"])), row["embedded"])
                    for row in groups
                ] == [(sorted([str(ann), str(mara)]), True)]
                assert await _resolved_member_counts(store, names) == [2]
        finally:
            for key, name in zip(keys, names, strict=True):
                await _cleanup(store, key, name)
            await store.close()

    @pytest.mark.parametrize("verb", ["add", "update"])
    async def test_roll_forward_replaces_superseded_resolved_entity(
        self, monkeypatch: pytest.MonkeyPatch, verb: str
    ) -> None:
        """Recovery replaces the resolved entity a grown component supersedes.

        Two documents already share one resolved entity. A third job adds a
        matching mention, then dies after its commit and before its cleanup.
        The join is made by the cleanup, so the third mention is still alone
        at that point. Recovery joins it and deletes the old resolved entity,
        which leaves one resolved entity with three members. An uninterrupted
        run of the same steps is the control.
        """
        control = await _grow_component(
            "Zzxqy Alphaprobe", verb=verb, monkeypatch=monkeypatch, crash=False
        )
        crashed = await _grow_component(
            "Qvwxz Betaprobe", verb=verb, monkeypatch=monkeypatch, crash=True
        )

        assert control["final"] == [3]
        assert crashed["before_resume"] == [2]
        assert crashed["status_after"] == "done"
        assert crashed["final"] == control["final"]


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestRecoveryIsIdempotent:
    """Recovery may run repeatedly, as a crash during recovery would cause."""

    async def test_reopening_twice_changes_nothing_the_second_time(
        self,
        monkeypatch: pytest.MonkeyPatch,
        noop_graph: tuple[GraphStore, Graph],
    ) -> None:
        """A second open finds no incomplete job and leaves the graph alone."""
        store, graph = noop_graph
        key = f"crash://twice-{uuid4().hex}"
        try:
            _kill_recovery(monkeypatch)
            _die_after_pending_writes(monkeypatch)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, "crash twice. " * 60)])
            await _reopen_until_settled(store, key, _NoopExtractor())
            after_first = await _graph_state(store, key)

            # Relate allows one open writer per directory, so the first store
            # releases the graph while the second store opens it.
            await store.close()
            second_store = build_test_store()
            try:
                await second_store.connect()
                await Graph.open(
                    schema=DEFAULT_SCHEMA,
                    graph_store=second_store,
                    embedder=_FixedEmbedder(),
                    extractor=_NoopExtractor(),
                    extraction_settings=ExtractionSettings(mode="gliner"),
                )
            finally:
                await second_store.close()
                await store.connect()
            assert await _graph_state(store, key) == after_first
            assert await _job_status(store, key) is None
        finally:
            await _cleanup(store, key, None)


class TestCrashDuringCommit:
    """A commit that fails part way through leaves a settled graph.

    A backend with multi-statement transactions undoes the whole commit, so the
    job is rolled back. A backend without them keeps the statements that ran, so
    the commit is finished instead of rolled back, whether the worker died or is
    still running when the commit fails. Either way no pending tag survives and
    the job ends settled.
    """

    @pytest.mark.parametrize("worker_dies", [True, False])
    async def test_recovery_settles_a_commit_that_failed_after_writing_rows(
        self,
        monkeypatch: pytest.MonkeyPatch,
        noop_graph: tuple[GraphStore, Graph],
        worker_dies: bool,
    ) -> None:
        """Recovery leaves no pending rows and either keeps or drops the document."""
        store, graph = noop_graph
        key = f"crash://mid-commit-{uuid4().hex}"
        job_ids: list[str] = []
        try:
            if worker_dies:
                _kill_recovery(monkeypatch)

            async def fail_before_tags_clear(*args: object, **kwargs: object) -> None:
                job_ids.append(str(kwargs["job_id"]))
                raise RuntimeError("worker failed during commit")

            monkeypatch.setattr(
                "agrag.ingestion._cutover.clear_job_tags", fail_before_tags_clear
            )
            with pytest.raises(RuntimeError, match="worker failed during commit"):
                await graph.add(documents=[_document(key, "mid commit text. " * 60)])
            monkeypatch.undo()
            rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) "
                "RETURN job.commit_started AS started",
                {"key": key},
            )
            if worker_dies:
                assert sum(await _tagged_rows(store, job_ids[0])) > 0
            _kill_recovery(monkeypatch)

            await _reopen_until_settled(store, key, _NoopExtractor())

            assert await _tagged_rows(store, job_ids[0]) == (0, 0)
            if store.rolls_back_failed_transactions:
                assert await _job_status(store, key) in (None, "done")
                assert await _open_chunk_ids(store, key)
            else:
                assert rows[0]["started"] is True
                assert await _job_status(store, key) == "done"
                assert await _open_chunk_ids(store, key)
        finally:
            await _cleanup(store, key, None)

    @pytest.mark.parametrize("crash_point", ["retraction", "close"])
    async def test_recovery_closes_the_replaced_versions_edges(
        self,
        monkeypatch: pytest.MonkeyPatch,
        noop_graph: tuple[GraphStore, Graph],
        crash_point: str,
    ) -> None:
        """A dead update leaves only the new version's chunks and claims open."""
        store, _ = noop_graph
        probe = f"Probe{uuid4().hex[:8]} Person"
        extractor = _ClaimProbeExtractor(probe)
        graph = await _open_graph(store, extractor, lease_ttl_seconds=3600)
        key = f"crash://mid-update-{uuid4().hex}"
        first = "first version crashprobe. " * 60
        second = "second version crashprobe. " * 60
        patched = (
            "agrag.ingestion._cutover.apply_plan_before_replay"
            if crash_point == "retraction"
            else "agrag.ingestion._cutover.close_open_has_part_edges"
        )
        try:
            await graph.add(documents=[_document(key, first)])
            first_ids = await _open_chunk_ids(store, key)
            assert await _claim_count(store, first_ids) > 0
            _kill_recovery(monkeypatch)

            async def fail_mid_commit(*args: object, **kwargs: object) -> None:
                raise RuntimeError("worker failed during commit")

            monkeypatch.setattr(patched, fail_mid_commit)
            with pytest.raises(RuntimeError, match="worker failed during commit"):
                await graph.update(key, text=second)
            monkeypatch.undo()
            _kill_recovery(monkeypatch)

            await _reopen_until_settled(store, key, extractor)

            hashes = await store.execute_read(
                "MATCH (d:Document {document_key: $key}) "
                "RETURN collect(d.current_content_hash) AS hashes",
                {"key": key},
            )
            assert hashes[0]["hashes"] == [_content_hash(second)]
            open_ids = await _open_chunk_ids(store, key)
            assert open_ids
            assert open_ids.isdisjoint(first_ids)
            assert await _claim_count(store, first_ids) == 0
            assert await _claim_count(store, open_ids) > 0
        finally:
            await _cleanup(store, key, probe)
