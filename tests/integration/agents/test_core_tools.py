"""Exercise the task agent's history and evidence tools against Neo4j."""

import json
from uuid import uuid4

import pytest

from agrag.agents.tools.core import make_core_tools
from agrag.chunking import Chunker
from agrag.common.data_models.decision import (
    DECISION_LABEL,
    DocumentSupport,
    EventSupportInput,
)
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.common.data_models.task import EventKind
from agrag.decisions import DecisionTraces
from agrag.history import ConversationHistory
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.retrieval import RetrievalSettings
from tests.integration._backend import await_indexes, build_test_store
from tests.integration.retrieval.evidence._corpus import (
    HARBOR_TEXT,
    BagOfWordsEmbedder,
    NoEntityExtractor,
    make_document,
)


async def test_core_history_tools_read_write_and_review_persisted_data() -> None:  # noqa: PLR0915
    """Core tools return paged history and persisted decision state."""
    run = uuid4().hex
    harbor_key = f"evidence://{run}/harbor"
    store = build_test_store()
    graph = await Graph.open(
        schema=GraphSchema(name="core-tools", version="1", entities=[], relations=[]),
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extractor=NoEntityExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=60),
    )
    await await_indexes(store)
    await graph.add(documents=[make_document(harbor_key, HARBOR_TEXT)])
    project_id = f"core-tools-{uuid4().hex}"
    task_name = f"task-{uuid4().hex}"
    history = ConversationHistory(
        store, project_id=project_id, agent_id="core-tools-test"
    )
    decisions = DecisionTraces(store, project_id=project_id, agent_id="core-tools-test")
    tools, _ = make_core_tools(
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        scope=frozenset({harbor_key}),
        task_name=task_name,
        history=history,
        decisions=decisions,
        fetched_ids=[],
        fetched_outcomes=[],
        max_chars=12_000,
        max_tool_calls=30,
        retrieval_settings=RetrievalSettings(),
    )
    tool_by_name = {item.name: item for item in tools}
    try:
        assert (
            await history.create_task(task_name, "Review source evidence.")
        ).recorded
        task_view = json.loads(await tool_by_name["get_task"].ainvoke({}))
        assert task_view["found"] is True

        await history.record_event(
            task_name, EventKind.NOTE, payload="first durable note"
        )
        event_two = await history.record_event(
            task_name, EventKind.NOTE, payload="second durable note"
        )
        event_page = json.loads(
            await tool_by_name["list_events"].ainvoke(
                {"task_name": task_name, "after_sequence": 0, "limit": 1}
            )
        )
        assert [event["payload"] for event in event_page["events"]] == [
            "first durable note"
        ]
        next_event_page = json.loads(
            await tool_by_name["list_events"].ainvoke(
                {"task_name": task_name, "after_sequence": 1, "limit": 1}
            )
        )
        assert [event["payload"] for event in next_event_page["events"]] == [
            "second durable note"
        ]
        if event_two.event is None:
            pytest.fail("The second write must return the event it recorded")
        event_lookup = json.loads(
            await tool_by_name["fetch_event"].ainvoke(
                {"task_name": task_name, "sequence": event_two.event.sequence}
            )
        )
        assert event_lookup["event"]["payload"] == "second durable note"

        await tool_by_name["set_step"].ainvoke(
            {"name": "inspect source", "state": "in_progress", "kind": "read"}
        )
        await tool_by_name["set_step"].ainvoke(
            {"name": "write summary", "state": "in_progress", "kind": "analysis"}
        )
        step_page = json.loads(
            await tool_by_name["list_steps"].ainvoke(
                {"state": "in_progress", "limit": 1}
            )
        )
        assert [step["name"] for step in step_page["steps"]] == ["inspect source"]
        next_step_page = json.loads(
            await tool_by_name["list_steps"].ainvoke(
                {
                    "state": "in_progress",
                    "after_name": "inspect source",
                    "limit": 1,
                }
            )
        )
        assert [step["name"] for step in next_step_page["steps"]] == ["write summary"]

        found = json.loads(
            await tool_by_name["search_evidence"].ainvoke(
                {"query": "harbor lighthouse", "mode": EvidenceSearchMode.LEXICAL.value}
            )
        )
        evidence_id = found["hits"][0]["evidence_id"]
        fetched = json.loads(
            await tool_by_name["fetch_evidence"].ainvoke(
                {"evidence_ids": [evidence_id]}
            )
        )
        assert fetched["outcomes"][0]["status"] == "ok"
        neighboring_passages = [
            json.loads(
                await tool_by_name["navigate_document_tree"].ainvoke(
                    {"evidence_id": evidence_id, "relation": relation}
                )
            )
            for relation in ("previous", "next")
        ]
        assert sum(len(result["items"]) for result in neighboring_passages) > 0
        malformed_navigation = json.loads(
            await tool_by_name["navigate_document_tree"].ainvoke(
                {"evidence_id": "not-an-evidence-id", "relation": "next"}
            )
        )
        assert malformed_navigation["status"] == "malformed"

        recorded = json.loads(
            await tool_by_name["record_decision"].ainvoke(
                {
                    "choice_key": "harbor-policy",
                    "conclusion": "Retain the harbor record.",
                    "rationale": "The current passage supports retention.",
                    "supports": [{"evidence_id": evidence_id}],
                }
            )
        )
        decision_id = recorded["decision"]["id"]
        assert recorded["recorded"] is True
        assert recorded["decision"]["supports"][0]["kind"] == "document"
        for invalid_limit in (0, 51):
            for name, arguments in (
                ("list_support_history", {"decision_id": decision_id}),
                ("list_decisions_for_review", {}),
            ):
                limit_error = await tool_by_name[name].ainvoke(
                    {**arguments, "limit": invalid_limit}
                )
                assert limit_error == "Limit must be between 1 and 50."
        fetched_decision = json.loads(
            await tool_by_name["get_decision"].ainvoke({"decision_id": decision_id})
        )
        assert fetched_decision["decision"]["conclusion"] == "Retain the harbor record."
        support_history = json.loads(
            await tool_by_name["list_support_history"].ainvoke(
                {"decision_id": decision_id, "limit": 1}
            )
        )
        assert support_history["supports"][0]["evidence_id"] == evidence_id

        malformed_history = await tool_by_name["list_support_history"].ainvoke(
            {"decision_id": "not-a-uuid"}
        )
        assert malformed_history == "decision_id must be a UUID."

        await graph.add(documents=[make_document(harbor_key, "Harbor record revised.")])
        review_page = json.loads(
            await tool_by_name["list_decisions_for_review"].ainvoke({"limit": 5})
        )
        assert [decision["id"] for decision in review_page["decisions"]] == [
            decision_id
        ]
        continuation = json.loads(
            await tool_by_name["continue_decision_review"].ainvoke({"limit": 5})
        )
        assert continuation["processed"] == 1
        refreshed_search = json.loads(
            await tool_by_name["search_evidence"].ainvoke(
                {"query": "harbor revised", "mode": EvidenceSearchMode.LEXICAL.value}
            )
        )
        refreshed_id = refreshed_search["hits"][0]["evidence_id"]
        await tool_by_name["fetch_evidence"].ainvoke({"evidence_ids": [refreshed_id]})
        reaffirmed = json.loads(
            await tool_by_name["reaffirm_decision"].ainvoke(
                {
                    "decision_id": decision_id,
                    "evidence_ids": [refreshed_id],
                    "reason": "Reviewed the revised passage.",
                }
            )
        )
        assert reaffirmed["recorded"] is True
        persisted = await decisions.get_decision(recorded["decision"]["id"])
        if persisted.decision is None:
            pytest.fail("The reaffirmed decision must remain readable")
        assert persisted.decision.review_state.value == "clear"
        [support] = persisted.decision.supports
        if not isinstance(support, DocumentSupport):
            pytest.fail("The reaffirmed decision must cite a document")
        assert support.evidence_id == refreshed_id

        listed = json.loads(await tool_by_name["list_decisions"].ainvoke({}))
        assert listed["page"]["decisions"][0]["id"] == decision_id
        await store.ensure_fulltext_index(
            label=DECISION_LABEL, properties=["conclusion", "rationale"]
        )
        await await_indexes(store)
        precedent = json.loads(
            await tool_by_name["search_decisions"].ainvoke({"query": "Retain harbor"})
        )
        assert [hit["decision"]["id"] for hit in precedent] == [decision_id]
        completed = json.loads(
            await tool_by_name["set_step"].ainvoke(
                {
                    "name": "inspect source",
                    "state": "completed",
                    "kind": "read",
                    "result": "The retention decision has current support.",
                    "result_basis": "supported",
                    "supports": [{"decision_id": decision_id}],
                }
            )
        )
        assert completed["recorded"] is True
        assert completed["step"]["result_supports"][0]["kind"] == "decision"
        superseded = json.loads(
            await tool_by_name["supersede_decision"].ainvoke(
                {
                    "decision_id": decision_id,
                    "conclusion": "Review the revised harbor record.",
                    "rationale": "Replace the old retention instruction.",
                    "reason": "The current passage needs a revised instruction.",
                    "supports": [{"evidence_id": refreshed_id}],
                }
            )
        )
        assert superseded["recorded"] is True
        assert superseded["decision"]["review_reason"] == "consulted_source_changed"
        original_decision = json.loads(
            await tool_by_name["get_decision"].ainvoke({"decision_id": decision_id})
        )
        assert original_decision["decision"]["state"] == "superseded"
    finally:
        await store.execute_write(
            "MATCH (d:Decision {project_id: $project_id}) "
            "OPTIONAL MATCH (d)-[:HAS_SUPPORT]->(s) DETACH DELETE s, d",
            {"project_id": project_id},
        )
        await store.execute_write(
            "MATCH (t:HistoryTask {project_id: $project_id}) "
            "OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_STEP]->(child) "
            "DETACH DELETE child, t",
            {"project_id": project_id},
        )
        await store.execute_write(
            "MATCH (r:HistoryRequest {project_id: $project_id}) DETACH DELETE r",
            {"project_id": project_id},
        )
        await store.execute_write(
            "MATCH (p:HistoryProject {project_id: $project_id}) DETACH DELETE p",
            {"project_id": project_id},
        )
        prefix = f"evidence://{run}/"
        await store.execute_write(
            "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix "
            "OPTIONAL MATCH (d)-[:HAS_PART]->(c:Chunk) DETACH DELETE c, d",
            {"prefix": prefix},
        )
        await store.close()


async def test_records_decisions_the_tools_return() -> None:
    """Decision tools record the ids they deliver and ignore empty searches."""
    store = build_test_store()
    await store.connect()
    project_id = f"core-tools-{uuid4().hex}"
    task_name = f"task-{uuid4().hex}"
    history = ConversationHistory(store, project_id=project_id, agent_id="core-tools")
    decisions = DecisionTraces(store, project_id=project_id, agent_id="core-tools")
    try:
        created = await history.create_task(task_name, "Keep the harbor record.")
        assert created.recorded
        event = await history.record_event(
            task_name, EventKind.NOTE, payload="harbor record is current"
        )
        if event.event is None:
            pytest.fail("The harbor note was not recorded")
        seeded = await decisions.record_decision(
            task_name,
            "harbor-policy",
            "Keep the harbor record.",
            "The note supports retention.",
            supports=[
                EventSupportInput(task_name=task_name, sequence=event.event.sequence)
            ],
        )
        if seeded.decision is None:
            pytest.fail("The harbor policy decision was not recorded")
        decision_id = str(seeded.decision.id)
        await store.ensure_fulltext_index(
            label=DECISION_LABEL, properties=["conclusion", "rationale"]
        )
        await await_indexes(store)
        tools, run_state = make_core_tools(
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            scope=frozenset(),
            task_name=task_name,
            history=history,
            decisions=decisions,
            fetched_ids=[],
            fetched_outcomes=[],
            max_chars=12_000,
            max_tool_calls=30,
            retrieval_settings=RetrievalSettings(),
        )
        tool_by_name = {item.name: item for item in tools}

        await tool_by_name["search_decisions"].ainvoke({"query": "harbor retention"})
        await tool_by_name["get_decision"].ainvoke({"decision_id": decision_id})
        assert run_state.decisions_read == [decision_id]

        await tool_by_name["search_decisions"].ainvoke({"query": "no such decision"})
        assert run_state.decisions_read == [decision_id]

        resumed_tools, resumed_state = make_core_tools(
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            scope=frozenset(),
            task_name=task_name,
            history=history,
            decisions=decisions,
            fetched_ids=[],
            fetched_outcomes=[],
            max_chars=12_000,
            max_tool_calls=30,
            retrieval_settings=RetrievalSettings(),
        )
        await {item.name: item for item in resumed_tools}["get_task"].ainvoke({})
        assert resumed_state.decisions_read == [decision_id]

        await store.execute_write(
            "MATCH (t:HistoryTask {_agrag_history_record: true, project_id: "
            "$project_id, "
            "name: $task_name}) REMOVE t.read_decision_ids",
            {"project_id": project_id, "task_name": task_name},
        )
        legacy_tools, legacy_state = make_core_tools(
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            scope=frozenset(),
            task_name=task_name,
            history=history,
            decisions=decisions,
            fetched_ids=[],
            fetched_outcomes=[],
            max_chars=12_000,
            max_tool_calls=30,
            retrieval_settings=RetrievalSettings(),
        )
        await {item.name: item for item in legacy_tools}["get_task"].ainvoke({})
        assert legacy_state.decisions_read == [decision_id]
        assert legacy_state.recording_failed is True
    finally:
        await store.execute_write(
            "MATCH (d:Decision {project_id: $project_id}) "
            "OPTIONAL MATCH (d)-[:HAS_SUPPORT]->(s) DETACH DELETE s, d",
            {"project_id": project_id},
        )
        await store.execute_write(
            "MATCH (t:HistoryTask {project_id: $project_id}) "
            "OPTIONAL MATCH (t)-[:HAS_EVENT]->(e) DETACH DELETE e, t",
            {"project_id": project_id},
        )
        await store.execute_write(
            "MATCH (p:HistoryProject {project_id: $project_id}) DETACH DELETE p",
            {"project_id": project_id},
        )
        await store.close()


async def test_unknown_entity_label_returns_the_error_text() -> None:
    """An unknown label reaches the model as text without failing retrieval."""
    run = uuid4().hex
    person_label = f"Person_{run}"
    harbor_key = f"evidence://{run}/harbor"
    store = build_test_store()
    schema = GraphSchema(
        name="core-tools",
        version="1",
        entities=[EntityType(label=person_label, description="A person.")],
        relations=[],
    )
    graph = await Graph.open(
        schema=schema,
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extractor=NoEntityExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=60),
    )
    await await_indexes(store)
    await graph.add(documents=[make_document(harbor_key, HARBOR_TEXT)])
    project_id = f"core-tools-{uuid4().hex}"
    history = ConversationHistory(
        store, project_id=project_id, agent_id="core-tools-test"
    )
    decisions = DecisionTraces(store, project_id=project_id, agent_id="core-tools-test")
    tools, run_state = make_core_tools(
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        scope=frozenset({harbor_key}),
        task_name=f"task-{uuid4().hex}",
        history=history,
        decisions=decisions,
        fetched_ids=[],
        fetched_outcomes=[],
        max_chars=12_000,
        max_tool_calls=30,
        retrieval_settings=RetrievalSettings(),
    )
    try:
        tool_by_name = {item.name: item for item in tools}

        output = await tool_by_name["entity_search"].ainvoke(
            {"query": "harbor", "labels": ["Company"]}
        )

        assert "Company" in output
        assert person_label in output
        assert run_state.retrieval_failed is False
    finally:
        await store.execute_write(
            "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix "
            "MATCH (d)-[:HAS_PART]->(c:Chunk) DETACH DELETE c, d",
            {"prefix": f"evidence://{run}/"},
        )
        await store.execute_write(
            "MATCH (n) WHERE any(label IN labels(n) WHERE label ENDS WITH $run) "
            "DETACH DELETE n",
            {"run": run},
        )
        await store.execute_write("MATCH (s:StoredSchema) DETACH DELETE s")
        await store.close()


async def test_fetch_evidence_notes_only_the_bound_task() -> None:
    """A model-supplied task name cannot direct the fetch note to another task."""
    run = uuid4().hex
    harbor_key = f"evidence://{run}/harbor"
    store = build_test_store()
    graph = await Graph.open(
        schema=GraphSchema(name="core-tools", version="1", entities=[], relations=[]),
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extractor=NoEntityExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=60),
    )
    await await_indexes(store)
    await graph.add(documents=[make_document(harbor_key, HARBOR_TEXT)])
    project_id = f"core-tools-{uuid4().hex}"
    bound_task = f"task-{uuid4().hex}"
    other_task = f"task-{uuid4().hex}"
    history = ConversationHistory(
        store, project_id=project_id, agent_id="core-tools-test"
    )
    decisions = DecisionTraces(store, project_id=project_id, agent_id="core-tools-test")
    tools, _ = make_core_tools(
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        scope=frozenset({harbor_key}),
        task_name=bound_task,
        history=history,
        decisions=decisions,
        fetched_ids=[],
        fetched_outcomes=[],
        max_chars=12_000,
        max_tool_calls=30,
        retrieval_settings=RetrievalSettings(),
    )
    tool_by_name = {item.name: item for item in tools}
    await history.create_task(bound_task, "Review source evidence.")
    await history.create_task(other_task, "Unrelated work.")
    found = json.loads(
        await tool_by_name["search_evidence"].ainvoke(
            {"query": "harbor lighthouse", "mode": EvidenceSearchMode.LEXICAL.value}
        )
    )
    evidence_id = found["hits"][0]["evidence_id"]

    await tool_by_name["fetch_evidence"].ainvoke(
        {"evidence_ids": [evidence_id], "attribute_to_task": other_task}
    )

    other_events = await history.list_events(other_task)
    bound_events = await history.list_events(bound_task)
    assert [event.tool_name for event in other_events.events] == []
    assert [event.tool_name for event in bound_events.events] == ["fetched_evidence"]
