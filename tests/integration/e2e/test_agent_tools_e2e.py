"""E2E test of the default agent's tools over a real seeded graph, with no LLM.

Seeds a small graph through ``Graph.add`` in two documents. It then calls the
tools that the agent gets, the reading tools and the history tools, the way the agent
does (``tool.ainvoke``), and checks what the agent would read:

- search names the expected passages and entities;
- a document scope hides the other document's passages and entities, and open
  cannot read an id from outside the scope.
"""

import hashlib
import importlib.util
import re
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest

from agrag.agents.middleware import RunState
from agrag.agents.tools.core import make_core_tools
from agrag.agents.tools.reading import make_reading_tools
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import (
    Document,
    DocumentFamily,
    SourceFormat,
)
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.cypher.entities import validate_identifier
from agrag.decisions import DecisionTraces
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.retrieval import RetrievalSettings
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration._schema_cleanup import delete_resolved_entities, drop_schema_for


neo4j_missing = importlib.util.find_spec("neo4j") is None

_KEYWORD_VECTORS = {
    "alice": [3.0, 1.0, -2.0, 1.0],
    "bob": [1.0, -3.0, 1.0, 2.0],
    "zed": [1.0, 1.0, 2.0, 0.0],
    "acme": [2.0, -1.0, 1.0, 3.0],
    "globex": [1.0, 3.0, 1.0, 0.0],
    "zeta": [1.0, 1.0, -4.0, 1.0],
    "paris": [1.0, -2.0, 0.0, 2.0],
}

_DOC_MAIN = (
    "Alice founded Acme. Bob works at Acme. Acme acquired Globex. "
    "Globex is located in Paris."
)
_DOC_OTHER = "Zed founded Zeta."

# Keyword -> (entity label kind, display name).
_ENTITY_KIND = {
    "alice": ("person", "Alice"),
    "bob": ("person", "Bob"),
    "zed": ("person", "Zed"),
    "acme": ("org", "Acme"),
    "globex": ("org", "Globex"),
    "zeta": ("org", "Zeta"),
    "paris": ("place", "Paris"),
}

# (source keyword, relation label, target keyword). A triple applies to a
# chunk that mentions both keywords.
_TRIPLES = (
    ("alice", "FOUNDED", "acme"),
    ("bob", "WORKS_AT", "acme"),
    ("acme", "ACQUIRED", "globex"),
    ("globex", "LOCATED_IN", "paris"),
    ("zed", "FOUNDED", "zeta"),
)


class _KeywordEmbedder(Embedder):
    """Give each known name its own direction, so search ranks are exact.

    The shared chunk vector index has 4 dimensions, so the vectors are 4-wide.
    Names of the same label are orthogonal, so resolution finds no duplicates.
    The vectors are off-axis so that vectors other suites left in the shared
    indexes rank below an exact name match. A text mentioning several names
    gets the sum of their vectors.
    """

    model = "keyword"

    async def dimensions(self) -> int:
        """Return 4 dimensions, matching the shared chunk index."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the summed keyword vectors, or a uniform vector for none.

        Neo4j rejects an all-zero query vector, so text with no keyword gets
        a neutral vector.
        """
        vectors: list[list[float]] = []
        for text in texts:
            words = set(re.findall(r"[a-z]+", text.lower()))
            total = [0.0] * 4
            for keyword, vector in _KEYWORD_VECTORS.items():
                if keyword in words:
                    total = [a + b for a, b in zip(total, vector, strict=True)]
            vectors.append(total if any(total) else [1.0] * 4)
        return vectors


class _TripleExtractor(Extractor):
    """Extract the known names and relation triples a chunk mentions."""

    def __init__(self, labels: dict[str, str]) -> None:
        """Store the graph label to use for each entity kind."""
        self._labels = labels

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return every known name in the chunk and the triples between them."""
        lowered = chunk.text.lower()
        entities: list[ExtractedEntity] = []
        index_by_keyword: dict[str, int] = {}
        for keyword, (kind, name) in _ENTITY_KIND.items():
            match = re.search(rf"\b{keyword}\b", lowered)
            if match is None:
                continue
            index_by_keyword[keyword] = len(entities)
            entities.append(
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label=self._labels[kind],
                    text=name,
                    char_start=match.start(),
                    char_end=match.end(),
                )
            )
        relations = [
            ExtractedRelation(
                chunk_id=chunk.id,
                label=label,
                source_index=index_by_keyword[source],
                target_index=index_by_keyword[target],
            )
            for source, label, target in _TRIPLES
            if source in index_by_keyword and target in index_by_keyword
        ]
        return ExtractionResult(
            entities=entities, relations=relations, extractor_name="e2e"
        )


def _document(uri: str, text: str) -> Document:
    """Build a prose document with a content-derived hash."""
    return Document(
        text=text,
        title=uri,
        uri=uri,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        loader_name="text",
        char_count=len(text),
    )


def _first_passage_handle(reply: str) -> str:
    """Return the first passage handle that a search reply names."""
    return re.findall(r"\bP\d+[a-z]{4}\b", reply)[0]


def _first_evidence_id(reply: str) -> str:
    """Return the first ev1 id that an open reply gives."""
    return re.findall(r"ev1:[^\s\]]+", reply)[0]


async def _core_tools(env: dict, scope_keys: list[str], task: str) -> list[Any]:
    """Build the default agent's tools over the seeded graph for one scope."""
    store: GraphStore = env["store"]
    history = ConversationHistory(store, project_id=env["project_id"], agent_id="e2e")
    await history.create_task(task, "Read the seeded graph.")
    decisions = DecisionTraces(store, project_id=env["project_id"], agent_id="e2e")
    run_state = RunState(max_tool_calls=50)
    reading_tools, _ = make_reading_tools(
        store,
        env["embedder"],
        document_scope=frozenset(scope_keys),
        run_state=run_state,
        timeout=30.0,
        retrieval_settings=RetrievalSettings(),
    )
    core_tools = make_core_tools(
        run_state=run_state,
        task_name=task,
        history=history,
        decisions=decisions,
    )
    return [*reading_tools, *core_tools]


async def _cleanup_task_history(store: GraphStore, project_id: str) -> None:
    """Delete the tasks, events and steps that the seeded tools wrote."""
    params = {"project_id": project_id}
    await store.execute_write(
        "MATCH (t:HistoryTask {project_id: $project_id}) "
        "OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_STEP]->(child) "
        "DETACH DELETE child, t",
        params,
    )
    await store.execute_write(
        "MATCH (r:HistoryRequest {project_id: $project_id}) DETACH DELETE r", params
    )
    await store.execute_write(
        "MATCH (p:HistoryProject {project_id: $project_id}) DETACH DELETE p", params
    )


def _tool(tools: list, name: str):  # type: ignore[no-untyped-def]
    """Return the tool with the given name."""
    return next(tool for tool in tools if tool.name == name)


async def _snapshot(
    store: GraphStore, labels: list[str], document_ids: list[str]
) -> dict[str, object]:
    """Read every node, relationship and chunk this test owns."""
    nodes = await store.execute_read(
        "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $labels) "
        "RETURN n.name AS name, n.id AS id ORDER BY name, id",
        {"labels": labels},
    )
    relations = await store.execute_read(
        "MATCH (a)-[r]->(b) WHERE any(l IN labels(a) WHERE l IN $labels) "
        "RETURN type(r) AS type, a.name AS source, b.name AS target "
        "ORDER BY type, source, target",
        {"labels": labels},
    )
    chunks = await store.execute_read(
        "MATCH (c:Chunk) WHERE c.document_node_id IN $ids RETURN count(c) AS total",
        {"ids": document_ids},
    )
    return {"nodes": nodes, "relations": relations, "chunks": chunks}


async def _cleanup(
    store: GraphStore,
    labels: list[str],
    document_ids: list[str],
) -> None:
    """Delete only the rows this test wrote, found by label and id."""
    await delete_resolved_entities(store, *labels)
    await store.execute_write(
        "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $labels) DETACH DELETE n",
        {"labels": labels},
    )
    await store.execute_write(
        "MATCH (c:Chunk) WHERE c.document_node_id IN $ids DETACH DELETE c",
        {"ids": document_ids},
    )
    await store.execute_write(
        "MATCH (d:Document) WHERE d.id IN $ids DETACH DELETE d",
        {"ids": document_ids},
    )


@asynccontextmanager
async def _seed_graph(*, one_add_call: bool) -> AsyncGenerator[dict, None]:
    """Seed the connected and the disconnected documents; clean up after.

    Args:
        one_add_call: Add both documents in one ``Graph.add`` call. When
            False, each document gets its own call.
    """
    suffix = uuid4().hex[:8]
    labels = {
        "person": validate_identifier(f"Person_{suffix}"),
        "org": validate_identifier(f"Org_{suffix}"),
        "place": validate_identifier(f"Place_{suffix}"),
    }
    schema = GraphSchema(
        name="agent_tools_e2e",
        version="1",
        entities=[
            EntityType(label=labels["person"], description="A person."),
            EntityType(label=labels["org"], description="An organization."),
            EntityType(label=labels["place"], description="A place."),
        ],
        relations=[
            RelationType(
                label="FOUNDED",
                description="A person founded an organization.",
                patterns=[(labels["person"], labels["org"])],
            ),
            RelationType(
                label="WORKS_AT",
                description="A person works at an organization.",
                patterns=[(labels["person"], labels["org"])],
            ),
            RelationType(
                label="ACQUIRED",
                description="An organization acquired another.",
                patterns=[(labels["org"], labels["org"])],
            ),
            RelationType(
                label="LOCATED_IN",
                description="An organization is located in a place.",
                patterns=[(labels["org"], labels["place"])],
            ),
        ],
    )
    main = _document(f"e2e://agent_tools/{suffix}/main", _DOC_MAIN)
    other = _document(f"e2e://agent_tools/{suffix}/other", _DOC_OTHER)
    # Chunks and the Document node share one id, derived from the document key.
    document_ids = [
        str(Document.node_id_for(document_key=doc.resolved_document_key))
        for doc in (main, other)
    ]
    embedder = _KeywordEmbedder()
    store = build_test_store()
    graph = await Graph.open(
        schema=schema,
        graph_store=store,
        embedder=embedder,
        extractor=_TripleExtractor(labels),
        extraction_settings=ExtractionSettings(mode="gliner"),
    )
    all_labels = list(labels.values())
    project_id = f"e2e-{suffix}"
    try:
        if one_add_call:
            await graph.add(documents=[main, other], error_policy="skip")
        else:
            await graph.add(documents=[main], error_policy="skip")
            await graph.add(documents=[other], error_policy="skip")
        yield {
            "store": store,
            "embedder": embedder,
            "schema": schema,
            "labels": labels,
            "suffix": suffix,
            "all_labels": all_labels,
            "main_id": document_ids[0],
            "other_id": document_ids[1],
            "main_key": main.resolved_document_key,
            "other_key": other.resolved_document_key,
            "project_id": project_id,
            "document_ids": document_ids,
        }
    finally:
        await _cleanup_task_history(store, project_id)
        await _cleanup(store, all_labels, document_ids)
        await drop_schema_for(store, *all_labels)
        await store.close()


@pytest.fixture
async def seeded() -> AsyncGenerator[dict, None]:
    """Seed the graph with one add call per document."""
    async with _seed_graph(one_add_call=False) as env:
        yield env


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
async def test_reading_tools_read_and_scope_the_seeded_graph(seeded: dict) -> None:
    """Search and open honour the document scope of the caller."""
    env = seeded
    full_scope_tools = await _core_tools(
        env, [env["main_key"], env["other_key"]], "full-scope"
    )
    main_scope_tools = await _core_tools(env, [env["main_key"]], "main-scope")

    alice = await _tool(main_scope_tools, "agrag_search").ainvoke(
        {"query": "Alice", "target": "passages"}
    )
    opened = await _tool(main_scope_tools, "agrag_open").ainvoke(
        {"ids": [_first_passage_handle(alice)]}
    )
    assert "Alice founded Acme" in opened

    zed_in_full = await _tool(full_scope_tools, "agrag_search").ainvoke(
        {"query": "Zed", "target": "passages"}
    )
    zed_opened_in_full = await _tool(full_scope_tools, "agrag_open").ainvoke(
        {"ids": [_first_passage_handle(zed_in_full)]}
    )
    assert "Zed founded Zeta" in zed_opened_in_full
    zed_from_main = await _tool(main_scope_tools, "agrag_open").ainvoke(
        {"ids": [_first_evidence_id(zed_opened_in_full)]}
    )
    assert "Zed founded Zeta" not in zed_from_main

    acme_in_full = await _tool(full_scope_tools, "agrag_search").ainvoke(
        {"query": "Acme", "target": "entities"}
    )
    assert "Acme" in acme_in_full
    zed_entities_in_main = await _tool(main_scope_tools, "agrag_search").ainvoke(
        {"query": "Zed", "target": "entities"}
    )
    assert "Zed" not in zed_entities_in_main
    assert "Zeta" not in zed_entities_in_main


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
async def test_one_add_call_with_two_documents_keeps_every_relation() -> None:
    """Relations extracted per chunk keep their endpoints in a joint add."""
    async with _seed_graph(one_add_call=True) as env:
        snapshot = await _snapshot(env["store"], env["all_labels"], env["document_ids"])
    relations = snapshot["relations"]
    assert isinstance(relations, list)
    assert [(r["type"], r["source"], r["target"]) for r in relations] == [
        ("ACQUIRED", "Acme", "Globex"),
        ("FOUNDED", "Alice", "Acme"),
        ("FOUNDED", "Zed", "Zeta"),
        ("LOCATED_IN", "Globex", "Paris"),
        ("WORKS_AT", "Bob", "Acme"),
    ]
