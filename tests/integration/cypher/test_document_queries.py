"""Document evidence, activation, and lease queries against Neo4j."""

import importlib.util
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.structure import (
    DOCUMENT_ACTIVATION_LABEL,
)
from agrag.cypher.documents import (
    document_cited_relation_endpoints_query,
    document_cited_relation_ids_query,
    purge_relation_evidence_query,
    record_activation_query,
    source_status_query,
)
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.graphdb.base import GraphStore
from tests.integration._backend import build_test_store


pytestmark = pytest.mark.neo4j_only


neo4j_missing = importlib.util.find_spec("neo4j") is None

_EVIDENCE_REL = "H1EvidenceTest"

# Each relation's source_chunk_ids mixes the document's own chunks, another
# document's chunk, and a chunk id that exists nowhere.
_RELATIONS: dict[str, tuple[str, str, list[str] | None]] = {
    "mixed": ("A", "B", ["c1", "other", "missing"]),
    "only_doc": ("C", "D", ["c1", "c2"]),
    "other_only": ("E", "F", ["other"]),
    "missing_only": ("G", "H", ["missing"]),
    "empty": ("C", "F", []),
    "null": ("D", "E", None),
}

_EXPECTED_AFTER_PURGE: dict[str, list[str] | str | None] = {
    "mixed": ["missing", "other"],
    "only_doc": "deleted",
    "other_only": ["other"],
    "missing_only": ["missing"],
    "empty": [],
    "null": None,
}


async def _seed_evidence(store: GraphStore, tag: str) -> None:
    """Create one document with two chunks, another document's chunk and relations.

    The relation set covers cases the cited-relation queries must include or
    skip: a mix of this document's and another document's chunks, only this
    document's chunks, only another document's chunk, only a missing id, an
    empty list, and no property at all.
    """
    document_id = f"{tag}-doc"
    for chunk, owner in (
        ("c1", document_id),
        ("c2", document_id),
        ("other", f"{tag}-doc2"),
    ):
        await store.execute_write(
            f"CREATE (:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
            "{id: $id, document_node_id: $document_node_id})",
            {"id": f"{tag}-{chunk}", "document_node_id": owner},
        )
    for entity in "ABCDEFGH":
        await store.execute_write(
            f"CREATE (:{NODE_IDENTITY_LABEL} {{id: $id}})",
            {"id": f"{tag}-{entity}"},
        )
    for relation, (source, target, chunk_names) in _RELATIONS.items():
        await store.execute_write(
            f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: $source}}), "
            f"(b:{NODE_IDENTITY_LABEL} {{id: $target}}) "
            f"CREATE (a)-[:{_EVIDENCE_REL} {{id: $id, source_chunk_ids: $ids}}]->(b)",
            {
                "source": f"{tag}-{source}",
                "target": f"{tag}-{target}",
                "id": f"{tag}-rel-{relation}",
                "ids": (
                    None
                    if chunk_names is None
                    else [f"{tag}-{name}" for name in chunk_names]
                ),
            },
        )


async def _relation_state(store: GraphStore, tag: str, relation: str) -> Any:
    """Return a relation's chunk ids with the tag removed, or ``deleted``."""
    rows = await store.execute_read(
        "MATCH ()-[r {id: $id}]->() RETURN r.source_chunk_ids AS ids",
        {"id": f"{tag}-rel-{relation}"},
    )
    if not rows:
        return "deleted"
    ids = rows[0]["ids"]
    if ids is None:
        return None
    return sorted(str(item).removeprefix(f"{tag}-") for item in ids)


class TestDocumentQueries:
    """Document queries preserve current evidence and activation state."""

    @pytest.fixture(autouse=True)
    async def setup_store(self) -> AsyncGenerator[None, None]:
        """Connect a Neo4j store and delete this test's nodes afterwards."""
        self.store = build_test_store()
        await self.store.connect()
        self.tag = f"h1-{uuid4().hex[:10]}"
        yield
        await self.store.execute_write(
            "MATCH (n) WHERE n.id STARTS WITH $tag DETACH DELETE n",
            {"tag": self.tag},
        )
        await self.store.close()

    async def test_document_queries_read_and_purge_only_its_evidence(self) -> None:
        """Only cited edges are returned, and shared evidence survives purge."""
        await _seed_evidence(self.store, self.tag)
        params = {"document_node_id": f"{self.tag}-doc", "limit": 100}
        uncited = {**params, "document_node_id": f"{self.tag}-uncited"}

        endpoint_query = document_cited_relation_endpoints_query()
        relation_query = document_cited_relation_ids_query()
        purge_query = purge_relation_evidence_query()
        endpoints = await self.store.execute_read(endpoint_query, params)
        relations = await self.store.execute_read(relation_query, params)

        assert {row["id"] for row in endpoints} == {
            f"{self.tag}-{name}" for name in "ABCD"
        }
        assert {row["id"] for row in relations} == {
            f"{self.tag}-rel-mixed",
            f"{self.tag}-rel-only_doc",
        }
        assert len(relations) == 2
        assert await self.store.execute_read(endpoint_query, uncited) == []
        assert await self.store.execute_read(relation_query, uncited) == []
        assert await self.store.execute_write(purge_query, uncited) == [{"deleted": 0}]
        assert await _relation_state(self.store, self.tag, "mixed") == [
            "c1",
            "missing",
            "other",
        ]

        assert await self.store.execute_write(purge_query, params) == [{"deleted": 1}]
        for relation, expected in _EXPECTED_AFTER_PURGE.items():
            assert await _relation_state(self.store, self.tag, relation) == expected

    async def test_activation_stores_sequence_and_timestamp(self) -> None:
        """An activation is recorded only for an existing document."""
        doc = f"{self.tag}-doc"
        await self.store.execute_write(
            f"CREATE (:{NODE_IDENTITY_LABEL}:Document {{id: $id}})", {"id": doc}
        )
        activated_at = datetime.now(UTC).isoformat()
        params = {
            "id": f"{self.tag}-activation",
            "document_node_id": doc,
            "document_key": f"{self.tag}-key",
            "verb": "add",
            "content_hash": "hash-1",
            "previous_content_hash": None,
            "version_id": "version-1",
            "job_id": f"{self.tag}-job",
            "activated_at": activated_at,
        }
        query = record_activation_query()

        assert (
            await self.store.execute_write(
                query, {**params, "document_node_id": f"{self.tag}-absent"}
            )
            == []
        )
        assert await self.store.execute_write(query, params) == [
            {"activation_sequence": 1}
        ]
        stored = await self.store.execute_read(
            f"MATCH (a:{NODE_IDENTITY_LABEL}:{DOCUMENT_ACTIVATION_LABEL} "
            "{id: $id}) RETURN a.activated_at AS activated_at",
            {"id": params["id"]},
        )
        assert stored == [{"activated_at": activated_at}]

    @pytest.mark.parametrize(
        ("lease_offset_seconds", "expected_expired"),
        [(-600, True), (600, False)],
    )
    async def test_source_status_reports_lease_expiry(
        self, lease_offset_seconds: int, expected_expired: bool
    ) -> None:
        """A pending lease is expired exactly when its deadline is in the past."""
        key = f"{self.tag}-key"
        created_at = datetime.now(UTC).isoformat()
        await self.store.execute_write(
            f"CREATE (:{NODE_IDENTITY_LABEL}:Document {{id: $id, document_key: $key, "
            "activation_sequence: 1, current_content_hash: 'hash-1'})",
            {"id": f"{self.tag}-doc", "key": key},
        )
        await self.store.execute_write(
            f"CREATE (:{CUTOVER_JOB_LABEL} {{id: $id, document_key: $key, "
            "state: 'pending', created_at: $created_at, "
            "lease_expires_at_ms: timestamp() + $offset})",
            {
                "id": f"{self.tag}-job",
                "key": key,
                "created_at": created_at,
                "offset": lease_offset_seconds * 1000,
            },
        )

        (row,) = await self.store.execute_read(
            source_status_query(), {"document_key": key}
        )
        assert row["document_exists"] is True
        assert row["content_hash"] == "hash-1"
        assert row["activation_sequence"] == 1
        assert row["lease_expired"] is expected_expired
        assert row["job_state"] == "pending"
        assert row["job_created_at"] == created_at
        assert isinstance(row["lease_expires_at_ms"], int)
