"""Exercise graph write tools through the in-memory MCP client.

The store is an empty isolated graph. Tests use client work or inject a
local extractor that finds no entities. Each test waits for its write jobs
to finish.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import Client

from agrag.common.data_models.entity_search import ExplorationStatus
from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    EvidenceSearchResult,
)
from agrag.evidence import entity_search, explore_relationships, search_evidence
from agrag.graphdb.base import GraphStore
from agrag.schema.loader import load_schema
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import (
    finish_job,
    graph_server,
    run_job,
    text_of,
)
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
)


_INLINE_SCHEMA = {
    "name": "mcp-operations",
    "version": "1",
    "entities": [],
    "relations": [],
}


async def _lexical_hits(
    store: GraphStore, query: str, document_key: str
) -> EvidenceSearchResult:
    """Run a lexical search over one document, reading the store directly."""
    return await search_evidence(
        store,
        BagOfWordsEmbedder(),
        query,
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({document_key}),
    )


def _item_for(items: list[dict[str, Any]], text: str) -> dict[str, Any]:
    """Return the pending item whose prompt holds ``text``."""
    return next(item for item in items if text in item["input"]["text"])


def _relation(label: str, source: str, target: str) -> dict[str, str]:
    """Return one relation in the shape a client submits."""
    return {"label": label, "source_text": source, "target_text": target}


@pytest.fixture
async def empty_store() -> AsyncIterator[GraphStore]:
    """Yield an unconnected store whose graph has no schema yet."""
    async with isolated_test_store() as (store, _environment):
        yield store


class TestMcpGraphWrites:
    """Graph writes need a schema, a writable server and an in-scope key."""

    async def test_add_reply_counts_run_chunks_and_results_make_source_current(
        self, empty_store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Add replies count the run's chunks, and saved results make it current."""
        monkeypatch.delenv("EXTRACTION_MODE", raising=False)
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "unused-model")
        key = "notes/ada.txt"
        async with Client(graph_server(empty_store)) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            added = await run_job(
                client,
                "agrag_add_document",
                {"document_key": key, "text": "Ada met Bob in Paris."},
            )
            pending = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
            [item] = pending.structured_content["items"]
            submitted = await run_job(
                client,
                "agrag_submit_work_results",
                {
                    "kind": "extraction",
                    "results": [
                        {
                            "item_id": item["item_id"],
                            "content_version": item["content_version"],
                            "output": {
                                "entities": [{"label": "Person", "text": "Ada"}]
                            },
                        }
                    ],
                },
            )
            listed = await client.call_tool(
                "agrag_list_documents", {"document_key": key}
            )

        [run] = added["runs"]
        assert "Ada met Bob in Paris." in item["input"]["text"]
        assert added["state"] == "done"
        assert added["embedding"] == "ready"
        assert run["document_key"] == key
        assert run["state"] == "complete"
        assert run["chunks_done"] == run["chunks_total"] >= 1
        assert submitted["state"] == "done"
        assert submitted["embedding"] == "ready"
        assert listed.structured_content["state"] == "current"
        assert listed.structured_content["run"]["state"] == "complete"

    async def test_get_job_accepts_a_wait_outside_the_allowed_range(
        self, empty_store: GraphStore
    ) -> None:
        """get_job clamps an oversized or negative wait instead of refusing it."""
        async with Client(graph_server(empty_store)) as client:
            schema = await run_job(
                client, "agrag_apply_schema_additions", {"schema": "default"}
            )
            for wait in (1000, -5):
                job = await client.call_tool(
                    "agrag_get_job",
                    {"job_id": schema["job_id"], "wait_seconds": wait},
                )
                assert job.is_error is False
                assert job.structured_content["state"] == "done"

    async def test_readable_results_are_saved_and_bad_items_are_dropped(
        self, empty_store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A submission saves every readable result and drops unsupported items.

        Here the unsupported items are an undeclared property, a relation the
        schema does not allow between these types, and an entity whose text is
        not in its passage. The result uses only declared types, so it is saved.
        """
        monkeypatch.setenv("EXTRACTION_MODE", "llm")
        texts = {
            "notes/ada.txt": "Ada met Bob in Paris.",
            "notes/bob.txt": "Bob works in Paris.",
            "notes/paris.txt": "Paris is a city.",
        }
        async with Client(graph_server(empty_store)) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            for key, text in texts.items():
                added = await run_job(
                    client, "agrag_add_document", {"document_key": key, "text": text}
                )
                assert added["state"] == "done"
            listed = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
            items = listed.structured_content["items"]

            def extraction_result(text: str, output: dict[str, Any]) -> dict[str, Any]:
                item = _item_for(items, text)
                return {
                    "item_id": item["item_id"],
                    "content_version": item["content_version"],
                    "output": output,
                }

            submitted = await run_job(
                client,
                "agrag_submit_work_results",
                {
                    "kind": "extraction",
                    "results": [
                        extraction_result(
                            texts["notes/ada.txt"],
                            {
                                "entities": [
                                    {
                                        "label": "Person",
                                        "text": "Ada",
                                        "properties": {"shoe_size": "9"},
                                    },
                                    {"label": "Person", "text": "Bob"},
                                ],
                                "relations": [
                                    {
                                        **_relation("KNOWS", "Ada", "Bob"),
                                        "quote": "Ada met Bob",
                                    },
                                    _relation("LIVES_IN", "Ada", "Bob"),
                                ],
                            },
                        ),
                        extraction_result(
                            texts["notes/bob.txt"],
                            {"entities": [{"label": "Person", "text": "Bob"}]},
                        ),
                        extraction_result(
                            texts["notes/paris.txt"],
                            {"entities": [{"label": "Person", "text": "Atlantis"}]},
                        ),
                    ],
                },
            )
            remaining = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
            scope = frozenset(texts)
            hits = {
                name: {
                    hit.name
                    for hit in (
                        await entity_search(
                            empty_store,
                            BagOfWordsEmbedder(),
                            name,
                            scope=scope,
                            mode=EvidenceSearchMode.LEXICAL,
                        )
                    ).hits
                }
                for name in ("Ada", "Bob", "Atlantis")
            }
            ada_hits = (
                await entity_search(
                    empty_store,
                    BagOfWordsEmbedder(),
                    "Ada",
                    scope=scope,
                    mode=EvidenceSearchMode.LEXICAL,
                )
            ).hits
            ada_id = next(hit.entity_id for hit in ada_hits if hit.name == "Ada")
            explored = await explore_relationships(empty_store, ada_id, scope=scope)
            shoe_size_rows = await empty_store.execute_read(
                "MATCH (n) WHERE n.shoe_size IS NOT NULL RETURN count(n) AS count",
                {},
            )
            relation_rows = await empty_store.execute_read(
                "MATCH ()-[r]->() WHERE type(r) IN $labels RETURN type(r) AS type",
                {"labels": ["KNOWS", "LIVES_IN"]},
            )

        report = submitted["result"]["report"]
        assert submitted["state"] == "done"
        assert submitted["embedding"] == "ready"
        assert submitted["result"]["accepted"] == 3
        assert submitted["result"]["errors"] == []
        assert report["entities_saved"] == 3
        assert report["relations_saved"] == 1
        assert report["entities_removed"] == 1
        assert report["relations_removed"] == 1
        assert report["removed_by_reason"] == {
            "property": 1,
            "off_pattern": 1,
            "not_in_text": 1,
        }
        assert report["top_removed_labels"] == {
            "LIVES_IN": 1,
            "Person": 1,
        }
        assert shoe_size_rows[0]["count"] == 0
        assert [row["type"] for row in relation_rows] == ["KNOWS"]
        assert remaining.structured_content["items"] == []
        assert "Ada" in hits["Ada"]
        assert "Bob" in hits["Bob"]
        assert "Atlantis" not in hits["Atlantis"]
        assert explored.status is ExplorationStatus.OK
        [knows] = [edge for edge in explored.edges if edge.relation_type == "KNOWS"]
        [passage] = knows.evidence
        assert passage.quote == "Ada met Bob"

    async def test_malformed_result_is_returned_and_the_others_are_saved(
        self, empty_store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A result without a content version is returned; the other one saves."""
        monkeypatch.setenv("EXTRACTION_MODE", "llm")
        texts = ["Ada met Bob in Paris.", "Bob works in Paris."]
        async with Client(graph_server(empty_store)) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            for index, text in enumerate(texts):
                added = await run_job(
                    client,
                    "agrag_add_document",
                    {"document_key": f"notes/{index}.txt", "text": text},
                )
                assert added["state"] == "done"
            listed = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
            items = listed.structured_content["items"]
            ada, bob = _item_for(items, texts[0]), _item_for(items, texts[1])

            submitted = await run_job(
                client,
                "agrag_submit_work_results",
                {
                    "kind": "extraction",
                    "results": [
                        {
                            "item_id": ada["item_id"],
                            "content_version": ada["content_version"],
                            "output": {
                                "entities": [{"label": "Person", "text": "Ada"}]
                            },
                        },
                        {
                            "item_id": bob["item_id"],
                            "output": {
                                "entities": [{"label": "Person", "text": "Bob"}]
                            },
                        },
                    ],
                },
            )
            remaining = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )

        assert submitted["state"] == "done"
        assert submitted["result"]["accepted"] == 1
        assert [error["item_id"] for error in submitted["result"]["errors"]] == [
            bob["item_id"]
        ]
        [remaining_item] = remaining.structured_content["items"]
        assert texts[1] in remaining_item["input"]["text"]

    @pytest.mark.parametrize(("mode", "pending"), [("hybrid", 1), ("gliner", 0)])
    async def test_selected_local_mode_controls_client_work(
        self,
        empty_store: GraphStore,
        monkeypatch: pytest.MonkeyPatch,
        mode: str,
        pending: int,
    ) -> None:
        """The selected local mode controls whether the client gets work."""
        monkeypatch.setenv("EXTRACTION_MODE", mode)
        async with Client(
            graph_server(empty_store, extractor=NoEntityExtractor())
        ) as client:
            schema = await run_job(
                client, "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"
            added = await run_job(
                client,
                "agrag_add_document",
                {
                    "document_key": "notes/local.txt",
                    "text": "One two three four five six seven eight nine.",
                },
            )
            assert added["state"] == "done"
            result = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
            assert result.is_error is False
            assert len(result.structured_content["items"]) == pending

    async def test_first_add_publishes_the_default_schema(
        self, empty_store: GraphStore
    ) -> None:
        """An add on an empty graph publishes the default schema and names it."""
        default_name = load_schema("default").name
        async with Client(graph_server(empty_store)) as client:
            added = await run_job(
                client,
                "agrag_add_document",
                {
                    "document_key": "notes/harbor.txt",
                    "text": "The lighthouse logged ferry signals.",
                },
            )
            stored = await client.call_tool("agrag_get_schema", {})
            found = await _lexical_hits(empty_store, "lighthouse", "notes/harbor.txt")

        assert added["state"] == "done"
        assert added["result"]["schema"] == default_name
        assert stored.structured_content["schema"]["name"] == default_name
        assert found.hits

    async def test_readding_a_document_key_replaces_its_text(
        self, empty_store: GraphStore
    ) -> None:
        """Adding an existing document key again replaces its stored text."""
        key = "notes/harbor.txt"
        async with Client(graph_server(empty_store)) as client:
            await run_job(
                client,
                "agrag_add_document",
                {"document_key": key, "text": "The lighthouse logged ferry signals."},
            )
            readded = await run_job(
                client,
                "agrag_add_document",
                {"document_key": key, "text": "The harbor closed for repairs."},
            )
            old = await _lexical_hits(empty_store, "lighthouse", key)
            new = await _lexical_hits(empty_store, "repairs", key)

        assert readded["state"] == "done"
        assert old.hits == []
        assert len(new.hits) == 1

    async def test_inline_note_under_a_path_key_is_not_linked_as_a_local_file(
        self, empty_store: GraphStore
    ) -> None:
        """A cited inline note keeps its path-shaped key out of links and paths."""
        key = "notes/harbor.txt"
        async with Client(graph_server(empty_store)) as client:
            await run_job(
                client,
                "agrag_add_document",
                {"document_key": key, "text": "The lighthouse logged ferry signals."},
            )
            found = await _lexical_hits(empty_store, "lighthouse", key)
            [hit] = found.hits
            await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": [hit.evidence_id]}
            )
            draft = f"The lighthouse logged ferry signals [{hit.evidence_id}]."
            checked = await client.call_tool(
                "agrag_check_citations",
                {"question": "What did the lighthouse log?", "draft": draft},
            )

        assert checked.is_error is False, text_of(checked)
        answer = checked.structured_content["answer_markdown"]
        [source] = checked.structured_content["summary"]["sources"]
        assert "inline://" not in answer
        assert source["link"] is None
        assert "### Sources" in answer

    async def test_concurrent_schema_setup_and_first_add_leave_one_schema(
        self, empty_store: GraphStore
    ) -> None:
        """A schema setup racing a first add on an empty graph leaves one schema."""
        default_name = load_schema("default").name
        async with Client(graph_server(empty_store)) as client:
            setup, added = await asyncio.gather(
                client.call_tool(
                    "agrag_apply_schema_additions", {"schema": _INLINE_SCHEMA}
                ),
                client.call_tool(
                    "agrag_add_document",
                    {
                        "document_key": "notes/harbor.txt",
                        "text": "The lighthouse logged ferry signals.",
                    },
                ),
            )
            setup_job = (
                None
                if setup.is_error
                else await finish_job(client, setup.structured_content["job_id"])
            )
            add_job = (
                None
                if added.is_error
                else await finish_job(client, added.structured_content["job_id"])
            )
            stored = await client.call_tool("agrag_get_schema", {})

        stored_name = stored.structured_content["schema"]["name"]
        assert stored_name in {_INLINE_SCHEMA["name"], default_name}
        assert setup_job is not None or add_job is not None
        if setup_job is not None and setup_job["state"] == "done":
            assert stored_name == _INLINE_SCHEMA["name"]
        if add_job is not None and add_job["state"] == "done":
            assert add_job["result"]["schema"] == stored_name

    async def test_schema_add_and_update_run_as_jobs_and_change_the_graph(
        self, empty_store: GraphStore
    ) -> None:
        """Adding then updating a document changes what search finds."""
        key = "notes/harbor.txt"
        async with Client(graph_server(empty_store)) as client:
            schema = await run_job(
                client, "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"

            added = await run_job(
                client,
                "agrag_add_document",
                {"document_key": key, "text": "The lighthouse logged ferry signals."},
            )
            assert added["state"] == "done"
            listed = await client.call_tool("agrag_list_documents", {})
            assert [
                row["document_key"] for row in listed.structured_content["documents"]
            ] == [key]
            found = await _lexical_hits(empty_store, "lighthouse", key)
            assert found.hits

            updated = await run_job(
                client,
                "agrag_update_document",
                {"document_key": key, "text": "The harbor log lists tide tables."},
            )
            assert updated["state"] == "done"
            stale = await _lexical_hits(empty_store, "lighthouse", key)
            fresh = await _lexical_hits(empty_store, "tide", key)

        assert stale.hits == []
        assert fresh.hits

    @pytest.mark.parametrize(
        ("narrow_settings", "reason"),
        [
            ({"read_only": True}, "read-only"),
            ({"scope_document_keys": "reports/"}, "outside the configured scope"),
        ],
        ids=["read-only", "out-of-scope"],
    )
    async def test_refused_writes_leave_the_graph_unchanged(
        self,
        empty_store: GraphStore,
        narrow_settings: dict[str, Any],
        reason: str,
    ) -> None:
        """A narrow server refuses a write before a job starts and stores nothing."""
        async with Client(graph_server(empty_store)) as writer:
            await run_job(writer, "agrag_apply_schema_additions", {"schema": "default"})

        async with Client(graph_server(empty_store, **narrow_settings)) as client:
            result = await client.call_tool(
                "agrag_add_document",
                {"document_key": "notes/harbor.txt", "text": "Harbor log."},
            )
        async with Client(graph_server(empty_store)) as writer:
            listed = await writer.call_tool("agrag_list_documents", {})

        assert result.is_error is True
        assert reason in text_of(result)
        assert listed.structured_content["documents"] == []

    async def test_refuses_a_schema_that_names_an_external_base(
        self, empty_store: GraphStore
    ) -> None:
        """A schema argument cannot pull in a schema from outside the call."""
        async with Client(graph_server(empty_store)) as client:
            result = await client.call_tool(
                "agrag_apply_schema_additions",
                {"schema": {"entities": [], "relations": [], "extends": "base.json"}},
            )

        assert result.is_error is True
        assert "external" in text_of(result).lower()

    async def test_graph_wide_schema_needs_every_document_in_scope(
        self, empty_store: GraphStore
    ) -> None:
        """Setting the schema is refused when the server only sees some documents."""
        narrow = graph_server(empty_store, scope_document_keys="reports/")
        async with Client(narrow) as client:
            result = await client.call_tool(
                "agrag_apply_schema_additions", {"schema": "default"}
            )

        assert result.is_error is True
        assert "scope must be '*'" in text_of(result)
