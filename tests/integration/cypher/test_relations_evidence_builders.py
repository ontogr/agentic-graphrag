"""Check relation and evidence Cypher builders against a real Neo4j graph.

The fixture seeds documents, chunks, entities and edges under a per-test id
prefix. Chunks and edges tagged with a pending job id are visible only to
queries that pass that job id. Every seeded node is deleted when the test ends.
"""

import importlib.util
from collections.abc import AsyncGenerator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.cypher.evidence import (
    evidence_chunk_at_offset_query,
    evidence_chunks_query,
    explore_edges_query,
)
from agrag.cypher.relations import (
    bfs_expand_query,
    close_has_part_query,
    entities_in_documents_query,
)
from tests.integration._isolation import require_neo4j_settings


pytestmark = pytest.mark.neo4j_only


neo4j_missing = importlib.util.find_spec("neo4j") is None


class _Neo4jRunner:
    """Runs raw Cypher against this case's Neo4j container.

    The cases run builder output directly on the driver and bypass the store
    wrapper.
    """

    def __init__(self) -> None:
        """Read the connection settings from the case's isolation context."""
        settings = require_neo4j_settings()
        self._uri = settings.uri
        self._auth = (
            settings.username,
            settings.password.get_secret_value(),
        )
        self._driver: Any = None

    async def connect(self) -> None:
        """Open the driver."""
        from neo4j import AsyncGraphDatabase  # noqa: PLC0415

        self._driver = AsyncGraphDatabase.driver(self._uri, auth=self._auth)

    async def close(self) -> None:
        """Close the driver."""
        await self._driver.close()

    async def execute_read(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Run a query and return its rows as dictionaries."""
        return await self._run(query, parameters)

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Run a write query and return its rows as dictionaries."""
        return await self._run(query, parameters)

    async def _run(
        self, query: str, parameters: Mapping[str, Any] | None
    ) -> list[dict[str, Any]]:
        """Run one query in an auto-commit session."""
        async with self._driver.session() as session:
            result = await session.run(query, dict(parameters or {}))
            return [record.data() async for record in result]


_CREATE_DOCUMENTS = (
    f"UNWIND $rows AS row CREATE (n:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL}) "
    "SET n += row"
)
_CREATE_CHUNKS = (
    f"UNWIND $rows AS row CREATE (n:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) SET n += row"
)
_CREATE_ENTITIES = (
    f"UNWIND $rows AS row CREATE (n:{NODE_IDENTITY_LABEL}:Person) SET n += row"
)
_CLOSED_AT = "2026-10-01T00:00:00+00:00"

# Document names, then chunks as (name, document, index, char_start, char_end,
# version, closed, pending).
_DOCUMENT_NAMES = ("doc_in", "doc_out", "doc_gone", "close_new")
_CHUNKS = (
    ("c_in_a", "doc_in", 0, 0, 10, "v2", False, False),
    ("c_in_b", "doc_in", 1, 10, 20, "v2", False, False),
    ("c_in_pending", "doc_in", 2, 20, 30, "v2", False, True),
    ("c_in_old", "doc_in", 3, 30, 40, "v1", True, False),
    ("c_out", "doc_out", 0, 0, 10, "v1", False, False),
    ("c_gone", "doc_gone", 0, 0, 10, "v1", True, False),
    ("new_open", "close_new", 0, 0, 0, "v2", False, False),
    ("new_keep", "close_new", 1, 0, 0, "v2", False, False),
    ("new_closed", "close_new", 2, 0, 0, "v1", True, False),
    ("new_pending", "close_new", 3, 0, 0, "v2", False, True),
)
_ENTITY_NAMES = (
    "seed",
    "e_in_a",
    "e_in_b",
    "e_chain",
    "e_pending",
    "e_old",
    "e_out",
    "e_gone",
)
_MENTIONS = (
    ("c_in_a", "e_in_a"),
    ("c_in_b", "e_in_b"),
    ("c_in_pending", "e_pending"),
    ("c_in_old", "e_old"),
    ("c_out", "e_out"),
    ("c_gone", "e_gone"),
)
# Relations as (name, start, end, source chunk names, pending).
_RELATIONS = (
    ("rel_in_a", "seed", "e_in_a", ("c_in_a",), False),
    ("rel_chain", "seed", "e_chain", (), False),
    ("rel_chain_in_b", "e_chain", "e_in_b", ("c_in_b",), False),
    ("rel_out", "seed", "e_out", ("c_out",), False),
    ("rel_old", "seed", "e_old", ("c_in_old",), False),
    ("rel_gone", "seed", "e_gone", ("c_gone",), False),
    ("rel_pending", "seed", "e_pending", ("c_in_pending",), True),
)

_ENTITY_CASES: list[tuple[tuple[str, ...], bool, set[str]]] = [
    (("doc_in",), False, {"e_in_a", "e_in_b"}),
    (("doc_in",), True, {"e_in_a", "e_in_b", "e_pending"}),
    (("doc_out",), False, {"e_out"}),
    (("doc_gone",), True, set()),
    (("missing",), False, set()),
]
_BFS_CASES: list[tuple[str, tuple[str, ...], bool, set[str]]] = [
    ("default", ("doc_in",), False, {"e_in_a", "e_old", "e_in_b"}),
    ("default", ("doc_in",), True, {"e_in_a", "e_old", "e_in_b", "e_pending"}),
    ("default", ("doc_out",), False, {"e_out"}),
    ("default", ("doc_gone",), False, {"e_gone"}),
    ("typed", ("doc_in",), False, {"e_in_a", "e_old", "e_in_b"}),
    ("typed", ("doc_in",), True, {"e_in_a", "e_old", "e_in_b", "e_pending"}),
    ("default", ("missing",), False, set()),
]
_EXPLORE_CASES: list[tuple[tuple[str, ...], tuple[str, ...], set[str]]] = [
    (("doc_in",), (), {"rel_in_a", "rel_old"}),
    (("doc_in",), ("WORKS_WITH",), {"rel_in_a", "rel_old"}),
    (("doc_out",), (), {"rel_out"}),
    (("doc_gone",), (), {"rel_gone"}),
    (("missing",), (), set()),
]
# Chunk cases as (by_chunk_id, document, chunk, hash prefix, returned chunks).
_CHUNK_CASES: list[tuple[bool, str, str | None, str, list[str]]] = [
    (False, "doc_in", None, "abc", ["c_in_a", "c_in_b", "c_in_old"]),
    (False, "doc_gone", None, "abc", []),
    (False, "doc_in", None, "zzz", []),
    (True, "doc_in", "c_in_a", "abc", ["c_in_a"]),
    (True, "doc_in", "c_in_old", "abc", ["c_in_old"]),
    (True, "doc_gone", "c_gone", "abc", []),
]
# The (version_id, closed_at) that each returned chunk must carry.
_CHUNK_HISTORY = {
    "c_in_a": ("v2", None),
    "c_in_b": ("v2", None),
    "c_in_old": ("v1", _CLOSED_AT),
}
# Offset cases as (document, char_start, returned chunks).
_OFFSET_CASES: list[tuple[str, int, list[str]]] = [
    ("doc_in", 12, ["c_in_b"]),
    ("doc_in", 35, ["c_in_old"]),
    ("doc_in", 25, []),
    ("doc_gone", 5, []),
    ("doc_in", 99, []),
]
# Close cases as (document, kept chunk names, chunk names closed by the run).
_CLOSE_CASES: list[tuple[str, tuple[str, ...], set[str]]] = [
    ("close", (), {"open", "keep"}),
    ("close", ("keep",), {"open"}),
    ("missing", (), set()),
]


def _link_query(rel_type: str) -> str:
    """Build Cypher creating one relationship per row between seeded nodes.

    Args:
        rel_type: The relationship type. It comes from a module constant.

    Returns:
        Cypher expecting ``$rows``, each with ``start``, ``end`` and ``props``.
    """
    return (
        f"UNWIND $rows AS row MATCH (a:{NODE_IDENTITY_LABEL} {{id: row.start}}) "
        f"MATCH (b:{NODE_IDENTITY_LABEL} {{id: row.end}}) "
        f"CREATE (a)-[r:{rel_type}]->(b) SET r += row.props"
    )


class TestRelationsEvidenceQueries:
    """Relation and evidence queries return the expected rows."""

    @pytest.fixture(autouse=True)
    async def seeded_graph(self) -> AsyncGenerator[None, None]:
        """Seed one graph under a fresh id prefix and delete it afterwards."""
        self.store = _Neo4jRunner()
        await self.store.connect()
        self.run = f"eq{uuid4().hex[:10]}"
        self.job = f"{self.run}-job"
        await self._seed()
        yield
        await self.store.execute_write(
            f"MATCH (n:{NODE_IDENTITY_LABEL}) WHERE n.id STARTS WITH $prefix "
            "DETACH DELETE n",
            {"prefix": f"{self.run}-"},
        )
        await self.store.close()

    def _id(self, name: str) -> str:
        """Return the seeded id for a short node name."""
        return f"{self.run}-{name}"

    def _name(self, node_id: str) -> str:
        """Return the short name for a seeded id."""
        return node_id.removeprefix(f"{self.run}-")

    async def _seed(self) -> None:
        """Create the documents, chunks, entities and edges that the cases read."""
        documents = [
            {
                "id": self._id(name),
                "document_key": name,
                "title": name,
                "uri": f"memory://{name}",
                "published_at": "2026-11-29",
                "metadata": '{"status": "published"}',
                "current_content_hash": f"hash-{name}",
                "activation_sequence": 1,
            }
            for name in _DOCUMENT_NAMES
        ]
        chunks: list[dict[str, Any]] = []
        part_edges: list[dict[str, Any]] = []
        for name, document, index, start, end, version, closed, pending in _CHUNKS:
            chunk: dict[str, Any] = {
                "id": self._id(name),
                "document_node_id": self._id(document),
                "content_hash": f"abc-{name}",
                "index": index,
                "char_start": start,
                "char_end": end,
                "text": name,
            }
            props: dict[str, Any] = {"version_id": version}
            if closed:
                props["invalid_at"] = _CLOSED_AT
            if pending:
                chunk[PENDING_JOB_ID_PROPERTY] = self.job
                props[PENDING_JOB_ID_PROPERTY] = self.job
            chunks.append(chunk)
            part_edges.append(
                {"start": self._id(document), "end": self._id(name), "props": props}
            )
        entities = [
            {"id": self._id(name), "name": name, "merge_key": self._id(name)}
            for name in _ENTITY_NAMES
        ]
        mentions = [
            {"start": self._id(chunk), "end": self._id(entity), "props": {}}
            for chunk, entity in _MENTIONS
        ]
        relations: list[dict[str, Any]] = []
        for name, start, end, sources, pending in _RELATIONS:
            props = {
                "id": self._id(name),
                "source_chunk_ids": [self._id(source) for source in sources],
            }
            if pending:
                props[PENDING_JOB_ID_PROPERTY] = self.job
            relations.append(
                {"start": self._id(start), "end": self._id(end), "props": props}
            )
        await self.store.execute_write(_CREATE_DOCUMENTS, {"rows": documents})
        await self.store.execute_write(_CREATE_CHUNKS, {"rows": chunks})
        await self.store.execute_write(_CREATE_ENTITIES, {"rows": entities})
        await self.store.execute_write(_link_query(HAS_PART), {"rows": part_edges})
        await self.store.execute_write(_link_query("MENTIONED_IN"), {"rows": mentions})
        await self.store.execute_write(_link_query("WORKS_WITH"), {"rows": relations})

    def _scope_ids(self, documents: Sequence[str]) -> list[str]:
        """Return the seeded ids for short document names."""
        return [self._id(name) for name in documents]

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.parametrize(("documents", "job_scoped", "expected"), _ENTITY_CASES)
    async def test_entities_in_documents_returns_scoped_entities(
        self,
        documents: tuple[str, ...],
        job_scoped: bool,
        expected: set[str],
    ) -> None:
        """Each entity mentioned in scope is returned once."""
        params = {
            "document_ids": self._scope_ids(documents),
            "job_id": self.job if job_scoped else None,
        }
        rows = await self.store.execute_read(entities_in_documents_query(), params)

        assert sorted(self._name(row["id"]) for row in rows) == sorted(expected)

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.parametrize(
        ("kind", "documents", "job_scoped", "expected"), _BFS_CASES
    )
    async def test_bfs_expand_returns_neighbors_in_scope(
        self,
        kind: str,
        documents: tuple[str, ...],
        job_scoped: bool,
        expected: set[str],
    ) -> None:
        """Each neighbor inside the document scope is returned once."""
        job_id = self.job if job_scoped else None
        if kind == "default":
            query, filter_params = bfs_expand_query(
                depth=2, document_ids=self._scope_ids(documents), job_id=job_id
            )
        else:
            query, filter_params = bfs_expand_query(
                depth=2,
                direction="outgoing",
                relation_types=["WORKS_WITH"],
                labels=["Person", "Organization"],
                document_ids=self._scope_ids(documents),
                job_id=job_id,
            )
        params = {
            **filter_params,
            "seed_ids": [self._id("seed")],
            "document_ids": self._scope_ids(documents),
            "job_id": job_id,
        }
        rows = await self.store.execute_read(query, params)

        assert sorted(self._name(row["id"]) for row in rows) == sorted(expected)

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.parametrize(
        ("documents", "relation_types", "expected"), _EXPLORE_CASES
    )
    async def test_explore_edges_returns_relations_with_supports(
        self,
        documents: tuple[str, ...],
        relation_types: tuple[str, ...],
        expected: set[str],
    ) -> None:
        """Relations to entities in scope carry their visible source passages."""
        params = {
            "node_ids": [self._id("seed")],
            "relation_types": list(relation_types or ("WORKS_WITH",)),
            "scope_ids": self._scope_ids(documents),
            "all_documents": False,
            "support_limit": 5,
            "row_limit": 100,
            "total_limit": 100,
            "include_derived": False,
            "derived_only": False,
        }
        rows = await self.store.execute_read(explore_edges_query(), params)

        targets = {
            "rel_in_a": "e_in_a",
            "rel_old": "e_old",
            "rel_out": "e_out",
            "rel_gone": "e_gone",
        }
        # Supports as (chunk, chunk text, version, closed at, document key, hash).
        supports = {
            "rel_in_a": [
                ("c_in_a", "c_in_a", "v2", None, "doc_in", "hash-doc_in"),
            ],
            "rel_old": [],
            "rel_out": [
                ("c_out", "c_out", "v1", None, "doc_out", "hash-doc_out"),
            ],
            "rel_gone": [],
        }
        assert sorted(self._name(row["relation_id"]) for row in rows) == sorted(
            expected
        )
        for row in rows:
            name = self._name(row["relation_id"])
            assert row["relation_type"] == "WORKS_WITH"
            assert self._name(row["source_id"]) == "seed"
            assert self._name(row["target_id"]) == targets[name]
            assert self._name(row["entity_id"]) == targets[name]
            assert row["name"] == targets[name]
            assert row["source_count"] == 1
            assert [
                (
                    self._name(support["chunk"]["id"]),
                    support["chunk"]["text"],
                    support["version_id"],
                    support["closed_at"],
                    support["document_key"],
                    support["current_content_hash"],
                )
                for support in row["supports"]
            ] == supports[name]
            assert row["source_merge_key"] == row["source_id"]
            assert row["target_merge_key"] == row["target_id"]
            assert row["derived"] is False
            assert row["rule_id"] is None
            assert row["premises"] == []
            assert row["entity"] == {
                "id": row["entity_id"],
                "name": row["name"],
                "merge_key": row["entity_id"],
                "embedding": None,
            }

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.parametrize(
        ("by_chunk_id", "document", "chunk", "prefix", "expected"),
        _CHUNK_CASES,
    )
    async def test_evidence_chunks_reads_document_versions(
        self,
        by_chunk_id: bool,
        document: str,
        chunk: str | None,
        prefix: str,
        expected: list[str],
    ) -> None:
        """Document chunks are read only while the document has an open edge."""
        params: dict[str, Any] = {
            "document_node_id": self._id(document),
            "content_hash_prefix": prefix,
        }
        if chunk is not None:
            params["chunk_id"] = self._id(chunk)
        rows = await self.store.execute_read(
            evidence_chunks_query(by_chunk_id=by_chunk_id), params
        )

        assert sorted(self._name(row["chunk"]["id"]) for row in rows) == expected
        assert {
            self._name(row["chunk"]["id"]): (row["version_id"], row["closed_at"])
            for row in rows
        } == {name: _CHUNK_HISTORY[name] for name in expected}
        if chunk == "c_in_a":
            [row] = rows
            assert row["chunk"]["content_hash"] == "abc-c_in_a"
            assert row["chunk"]["index"] == 0
            assert row["chunk"]["text"] == "c_in_a"
            assert row["version_id"] == "v2"
            assert row["closed_at"] is None
            assert row["document_key"] == "doc_in"
            assert row["title"] == "doc_in"
            assert row["uri"] == "memory://doc_in"
            assert row["published_at"] == "2026-11-29"
            assert row["document_metadata"] == '{"status": "published"}'
            assert row["current_content_hash"] == "hash-doc_in"
            assert row["activation_sequence"] == 1

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.parametrize(("document", "char_start", "expected"), _OFFSET_CASES)
    async def test_evidence_chunk_at_offset_returns_covering_chunk(
        self, document: str, char_start: int, expected: list[str]
    ) -> None:
        """The chunk at an offset is read only while the document has an open edge."""
        params = {
            "document_node_id": self._id(document),
            "content_hash_prefix": "abc",
            "char_start": char_start,
        }
        rows = await self.store.execute_read(evidence_chunk_at_offset_query(), params)

        assert [self._name(row["chunk"]["id"]) for row in rows] == expected
        assert [(row["version_id"], row["closed_at"]) for row in rows] == [
            _CHUNK_HISTORY[name] for name in expected
        ]
        if expected == ["c_in_b"]:
            [row] = rows
            assert row["version_id"] == "v2"
            assert row["document_key"] == "doc_in"
            assert row["title"] == "doc_in"
            assert row["current_content_hash"] == "hash-doc_in"
            assert row["activation_sequence"] == 1

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.parametrize(("document", "keep", "expected"), _CLOSE_CASES)
    async def test_close_has_part_closes_committed_edges(
        self, document: str, keep: tuple[str, ...], expected: set[str]
    ) -> None:
        """Closing stamps the open committed edges that are not kept."""
        document_id = self._id("close_new" if document == "close" else "missing")
        closed_at = datetime.now(UTC).isoformat()
        rows = await self.store.execute_write(
            close_has_part_query(),
            {
                "document_node_id": document_id,
                "keep_node_ids": [self._id(f"new_{name}") for name in keep],
                "closed_at": closed_at,
                "job_id": None,
            },
        )
        values = await self._closed_values(document_id)

        assert rows == [{"closed": len(expected)}]
        assert {key for key, value in values.items() if value == closed_at} == expected
        if document == "close":
            assert values["closed"] == "2026-10-01T00:00:00+00:00"
            assert "pending" not in values

    async def _closed_values(self, document_id: str) -> dict[str, str]:
        """Return the invalid_at text of each closed edge of one document."""
        rows = await self.store.execute_read(
            f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} {{id: $document_id}})"
            f"-[r:{HAS_PART}]->(c) WHERE r.invalid_at IS NOT NULL "
            "RETURN c.id AS id, toString(r.invalid_at) AS invalid_at",
            {"document_id": document_id},
        )
        return {
            self._name(row["id"]).split("_", 1)[1]: row["invalid_at"] for row in rows
        }
