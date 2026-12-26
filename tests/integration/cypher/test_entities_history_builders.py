"""Check entity and history Cypher builders against a real Neo4j graph.

Each test runs a builder over a seeded graph and checks the returned rows and
the resulting graph state. Seeded ids carry a per-test tag, and the fixture
deletes every node the test created.
"""

import importlib.util
from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.decision import (
    DECISION_LABEL,
    DEPENDS_ON,
    HAS_SUPPORT,
    MADE,
    SUPPORT_LABEL,
)
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.structure import HAS_PART
from agrag.common.data_models.task import (
    HISTORY_RECORD_PROPERTY,
    PROJECT_LABEL,
    TASK_LABEL,
)
from agrag.cypher.decision_review import expand_review_unit_query
from agrag.cypher.entities import (
    NODE_IDENTITY_LABEL,
    load_chunks_by_id_query,
)
from agrag.cypher.history import create_decision_query
from agrag.cypher.resolution_write import delete_entities_query
from agrag.graphdb.base import GraphStore
from tests.integration._backend import build_test_store


pytestmark = pytest.mark.neo4j_only


neo4j_missing = importlib.util.find_spec("neo4j") is None


async def _seed_chunk(store: GraphStore, chunk_id: str) -> None:
    await store.execute_write(
        f"CREATE (:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $id}})", {"id": chunk_id}
    )


async def _seed_entity(store: GraphStore, entity_id: str) -> None:
    await store.execute_write(
        f"CREATE (:{NODE_IDENTITY_LABEL} {{id: $id, name: $id}})", {"id": entity_id}
    )


async def _seed_document_edge(
    store: GraphStore,
    *,
    chunk_id: str,
    edge_id: str,
    invalid_at: str | None = None,
    job_id: str | None = None,
) -> None:
    """Attach a chunk to a Document through one HAS_PART edge."""
    await store.execute_write(
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk_id}}) "
        f"CREATE (:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} {{id: $edge_id + '-doc'}})"
        f"-[part:{HAS_PART}]->(chunk) "
        "SET part.invalid_at = $invalid_at, "
        f"part.{PENDING_JOB_ID_PROPERTY} = $job_id",
        {
            "chunk_id": chunk_id,
            "edge_id": edge_id,
            "invalid_at": invalid_at,
            "job_id": job_id,
        },
    )


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestEntitiesHistoryBuilders:
    """Entity and history builders return the expected rows and state."""

    @pytest.fixture(autouse=True)
    async def setup_store(self) -> AsyncGenerator[None, None]:
        """Connect a store and remove this test's nodes afterwards."""
        self.store = build_test_store()
        await self.store.connect()
        self.tag = f"ent{uuid4().hex[:12]}"
        yield
        await self.store.execute_write(
            "MATCH (n) WHERE toString(n.id) CONTAINS $tag "
            "OR toString(n.project_id) CONTAINS $tag DETACH DELETE n",
            {"tag": self.tag},
        )
        await self.store.close()

    @pytest.mark.parametrize(
        ("job_id", "expected"),
        [
            (
                None,
                {"none", "valid", "otherjob", "myjob", "myjob-invalid"},
            ),
            (
                "job-x",
                {"none", "valid", "otherjob", "myjob"},
            ),
        ],
        ids=["committed_only", "job_scoped"],
    )
    async def test_chunk_load_follows_valid_document_edges(
        self, job_id: str | None, expected: set[str]
    ) -> None:
        """Chunk rows follow the HAS_PART rule in each visibility mode.

        A chunk with no document, one with a valid committed edge, and one
        whose only edge belongs to another job are returned. A chunk whose
        only edge is invalid is rejected. A chunk with an edge owned by the
        queried job is returned only when that edge is valid.
        """
        tag = self.tag
        chunks = {
            "none": None,
            "valid": {"invalid_at": None, "job_id": None},
            "invalid": {"invalid_at": "2026-01-01T00:00:00+00:00", "job_id": None},
            "otherjob": {"invalid_at": None, "job_id": "job-y"},
            "myjob": {"invalid_at": None, "job_id": "job-x"},
            "myjob-invalid": {
                "invalid_at": "2026-01-01T00:00:00+00:00",
                "job_id": "job-x",
            },
        }
        for name, edge in chunks.items():
            chunk_id = f"{tag}-{name}"
            await _seed_chunk(self.store, chunk_id)
            if edge is not None:
                await _seed_document_edge(
                    self.store,
                    chunk_id=chunk_id,
                    edge_id=f"{tag}-{name}",
                    invalid_at=edge["invalid_at"],
                    job_id=edge["job_id"],
                )
        params = {
            "ids": [f"{tag}-{name}" for name in chunks] + [f"{tag}-missing"],
            "job_id": job_id,
        }
        rows = await self.store.execute_read(load_chunks_by_id_query(), params)

        assert sorted(row["n"]["id"] for row in rows) == sorted(
            f"{tag}-{name}" for name in expected
        )

    async def test_decision_create_stores_support_and_dependency(self) -> None:
        """A new decision is stored with its support and its dependency.

        The decision is created under a task, with one support that depends on
        an existing decision.
        """
        tag = self.tag
        decision_id = f"{tag}-decision"
        target_id = f"{tag}-target"
        await self.store.execute_write(
            f"CREATE (:{PROJECT_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "project_id: $project}) "
            f"CREATE (t:{TASK_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $task, project_id: $project}) "
            f"CREATE (:{DECISION_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $target, project_id: $project})",
            {"project": tag, "task": f"{tag}-task", "target": target_id},
        )

        rows = await self.store.execute_write(
            create_decision_query(),
            {
                "task_id": f"{tag}-task",
                "project_id": tag,
                "decision": {
                    "id": decision_id,
                    "project_id": tag,
                    "state": "active",
                    "choice": "use a",
                    "created_at": "2026-01-01T00:00:00+00:00",
                },
                "supports": [
                    {
                        "kind": "document",
                        "ordinal": 0,
                        "current": True,
                        "evidence_id": f"{tag}-ev",
                        "target_decision_id": target_id,
                    }
                ],
            },
        )

        stored = await self.store.execute_read(
            f"MATCH (d:{DECISION_LABEL} {{id: $id}}) "
            f"OPTIONAL MATCH (d)-[:{HAS_SUPPORT}]->(s:{SUPPORT_LABEL}) "
            f"OPTIONAL MATCH (d)-[:{DEPENDS_ON}]->(t) "
            "RETURN properties(d) AS decision, "
            "collect(DISTINCT properties(s)) AS supports, "
            "collect(DISTINCT t.id) AS dependencies",
            {"id": decision_id},
        )
        decision = dict(stored[0]["decision"])
        assert [row["id"] for row in rows] == [decision_id]
        assert decision.pop("id") == decision_id
        assert decision.pop("project_id") == tag
        assert decision == {
            "state": "active",
            "choice": "use a",
            "created_at": "2026-01-01T00:00:00+00:00",
            HISTORY_RECORD_PROPERTY: True,
        }
        assert stored[0]["supports"] == [
            {
                "kind": "document",
                "ordinal": 0,
                "current": True,
                "evidence_id": f"{tag}-ev",
                "target_decision_id": target_id,
                HISTORY_RECORD_PROPERTY: True,
            }
        ]
        assert stored[0]["dependencies"] == [target_id]

    async def test_review_expansion_flags_one_bounded_page(self) -> None:
        """Expansion flags one bounded page of active children.

        A parent has five dependents. One is superseded and one already carries
        the project's review epoch, so neither is flagged. Of the rest, the
        page limit allows three and the child limit flags two, which leaves the
        parent cursor on the second child and pending for more.
        """
        tag = self.tag
        project = tag
        await self.store.execute_write(
            f"CREATE (p:{PROJECT_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "project_id: $project, review_epoch: 3}) "
            f"CREATE (t:{TASK_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "project_id: $project}) "
            f"CREATE (t)-[:{MADE}]->(:{DECISION_LABEL} "
            f"{{{HISTORY_RECORD_PROPERTY}: true, id: $parent, "
            "project_id: $project, state: 'active'})",
            {"project": project, "parent": f"{tag}-parent"},
        )
        children = {
            "c00": "active",
            "c01": "active",
            "c02": "active",
            "c03": "superseded",
            "c04": "active",
        }
        for name, status in children.items():
            epoch = 3 if name == "c04" else None
            await self.store.execute_write(
                f"MATCH (parent:{DECISION_LABEL} {{id: $parent}}) "
                f"CREATE (child:{DECISION_LABEL} "
                f"{{{HISTORY_RECORD_PROPERTY}: true, id: $child, "
                "project_id: $project, state: $state, review_epoch: $epoch}) "
                f"CREATE (child)-[:{DEPENDS_ON}]->(parent)",
                {
                    "parent": f"{tag}-parent",
                    "child": f"{tag}-{name}",
                    "project": project,
                    "state": status,
                    "epoch": epoch,
                },
            )
        await self.store.execute_write(
            expand_review_unit_query(),
            {
                "project_id": project,
                "decision_id": f"{tag}-parent",
                "page_limit": 3,
                "child_limit": 2,
            },
        )
        rows = await self.store.execute_read(
            f"MATCH (d:{DECISION_LABEL}) WHERE d.project_id = $project "
            "RETURN d.id AS id, d.review_state AS state, "
            "d.review_pending AS pending, d.review_cursor AS cursor "
            "ORDER BY id",
            {"project": project},
        )

        assert [
            (
                row["id"].removeprefix(tag),
                row["state"],
                row["pending"],
                (row["cursor"] or "").removeprefix(tag),
            )
            for row in rows
        ] == [
            ("-c00", "needs_review", True, ""),
            ("-c01", "needs_review", True, ""),
            ("-c02", None, None, ""),
            ("-c03", None, None, ""),
            ("-c04", None, None, ""),
            ("-parent", None, True, "-c01"),
        ]

    async def test_delete_entities_removes_only_unevidenced_entities(self) -> None:
        """Entities without a valid chunk and document edge are deleted.

        An orphan entity, one whose only chunk has an invalid HAS_PART edge,
        and one whose chunk has no document are removed. An entity with a
        valid edge is kept, and an unknown id yields no row.
        """
        cases = {
            "orphan": None,
            "kept": {"invalid_at": None, "document": True},
            "invalid": {"invalid_at": "2026-01-01T00:00:00+00:00", "document": True},
            "nodoc": {"invalid_at": None, "document": False},
        }
        tag = self.tag
        for name, case in cases.items():
            entity_id = f"{tag}-{name}"
            await _seed_entity(self.store, entity_id)
            if case is None:
                continue
            chunk_id = f"{tag}-{name}-chunk"
            await _seed_chunk(self.store, chunk_id)
            await self.store.execute_write(
                f"MATCH (e:{NODE_IDENTITY_LABEL} {{id: $entity}}), "
                f"(c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}) "
                "CREATE (c)-[:MENTIONED_IN]->(e)",
                {"entity": entity_id, "chunk": chunk_id},
            )
            if case["document"]:
                await _seed_document_edge(
                    self.store,
                    chunk_id=chunk_id,
                    edge_id=f"{tag}-{name}",
                    invalid_at=case["invalid_at"],
                )
        ids = [f"{tag}-{name}" for name in cases] + [f"{tag}-missing"]
        rows = await self.store.execute_write(delete_entities_query(), {"ids": ids})
        remaining = await self.store.execute_read(
            f"MATCH (e:{NODE_IDENTITY_LABEL}) WHERE e.id IN $ids "
            "RETURN e.id AS id ORDER BY id",
            {"ids": ids},
        )

        assert sorted(row["entity_id"].removeprefix(tag) for row in rows) == [
            "-invalid",
            "-nodoc",
            "-orphan",
        ]
        assert [row["id"].removeprefix(tag) for row in remaining] == ["-kept"]
