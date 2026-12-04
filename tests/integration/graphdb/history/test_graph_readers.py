"""Integration tests for history isolation from generic knowledge graph labels."""

from uuid import uuid4

import pytest

from agrag.agents.tools.core import make_core_tools
from agrag.common.data_models.decision import (
    DecisionSupportInput,
    EventSupportInput,
)
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.task import EventKind, StepResultBasis, StepState
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.cypher.relations import bfs_expand_query, relationship_types_from_query
from agrag.decisions import DecisionTraces
from agrag.evidence import entity_search
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.retrieval import RetrievalSettings
from tests.integration._backend import await_indexes
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


async def _hidden_source(
    store: GraphStore, project: str, documents
) -> tuple[ConversationHistory, DecisionTraces, str]:
    """Record a task that read the harbor log, with one event and one decision."""
    scope = frozenset({documents.keep, documents.harbor})
    history = ConversationHistory(
        store, project_id=project, agent_id="agent", scope=scope
    )
    decisions = DecisionTraces(store, project_id=project, agent_id="agent", scope=scope)
    await history.create_task("source", "Read a document")
    await history.record_event(
        "source",
        EventKind.MESSAGE,
        payload="read the harbor log",
        read_document_keys=[documents.harbor],
    )
    source = await decisions.record_decision(
        "source",
        "choice",
        "the harbor log was read",
        "It was read in the source task.",
        supports=[EventSupportInput(task_name="source", sequence=1)],
    )
    if source.decision is None:
        pytest.fail("Expected source.decision to be present")
    return history, decisions, str(source.decision.id)


class TestGraphReaders:
    """Entity readers distinguish history records from knowledge entities."""

    async def test_reads_hide_a_task_that_read_an_out_of_scope_document(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """A task that read a document outside the scope is hidden by readers.

        The same task stays visible when it was created with a wider scope and
        when the reader selects every document with ``*``.
        """
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep}),
        )
        star = ConversationHistory(
            store, project_id=project, agent_id="agent", scope=frozenset({"*"})
        )
        created = await wide.create_task("scoped", "Read a document")
        if created.task is None:
            pytest.fail("Expected created.task to be present")

        event = await wide.record_event(
            "scoped",
            EventKind.MESSAGE,
            payload="read the harbor log",
            read_document_keys=[documents.harbor],
        )
        if event.event is None:
            pytest.fail("Expected event.event to be present")

        assert (await narrow.get_task("scoped")).found is False
        assert (await narrow.list_events("scoped")).found is False
        assert (await narrow.fetch_event("scoped", event.event.sequence)).found is False
        assert (await narrow.list_steps("scoped", StepState.NOT_STARTED)).steps == []
        assert (await star.get_task("scoped")).found is True

    async def test_decision_reads_leave_out_a_hidden_task(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """No decision read shows the decisions of a task outside the scope."""
        scope = frozenset({documents.keep, documents.harbor})
        wide = ConversationHistory(
            store, project_id=project, agent_id="agent", scope=scope
        )
        wide_decisions = DecisionTraces(
            store, project_id=project, agent_id="agent", scope=scope
        )
        narrow = DecisionTraces(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep}),
        )
        decision_ids = []
        for task, conclusion in (
            ("harbor-one", "the harbor closes"),
            ("harbor-two", "the harbor stays open"),
        ):
            await wide.create_task(task, "Read a document")
            await wide.record_event(
                task,
                EventKind.MESSAGE,
                payload="read the harbor log",
                read_document_keys=[documents.harbor],
            )
            result = await wide_decisions.record_decision(
                task,
                "harbor",
                conclusion,
                "From the harbor log.",
                supports=[EventSupportInput(task_name=task, sequence=1)],
            )
            if result.decision is None:
                pytest.fail("Expected result.decision to be present")
            decision_ids.append(result.decision.id)
        await store.execute_write(
            "MATCH (d:Decision {id: $id}) SET d.review_state = 'needs_review'",
            {"id": str(decision_ids[0])},
        )
        await await_indexes(store)

        assert (await wide_decisions.list_decisions("harbor-one")).found is True
        assert await wide_decisions.search_decisions("harbor")
        assert (await wide_decisions.list_conflicts()).groups
        assert (await wide_decisions.list_decisions_for_review()).decision_count == 1
        assert (await wide_decisions.list_support_history(decision_ids[0])).supports

        assert (await narrow.get_decision(decision_ids[0])).found is False
        assert (await narrow.list_decisions("harbor-one")).found is False
        assert await narrow.search_decisions("harbor") == []
        assert (await narrow.list_conflicts()).groups == []
        review = await narrow.list_decisions_for_review()
        assert (review.decisions, review.decision_count) == ([], 0)
        assert (await narrow.list_support_history(decision_ids[0])).supports == []

    async def test_narrow_scope_refuses_hidden_supports(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """A narrow scope cannot attach a hidden task or decision to its own task."""
        history, decisions, source_id = await _hidden_source(store, project, documents)
        narrow_scope = frozenset({documents.keep})
        narrow = ConversationHistory(
            store, project_id=project, agent_id="agent", scope=narrow_scope
        )
        narrow_decisions = DecisionTraces(
            store, project_id=project, agent_id="agent", scope=narrow_scope
        )
        await narrow.create_task("citing", "Cite hidden work")
        await narrow.record_event("citing", EventKind.MESSAGE, payload="a result")

        for support in (
            DecisionSupportInput(decision_id=source_id),
            EventSupportInput(task_name="source", sequence=1),
        ):
            step = await narrow.set_step(
                "citing",
                "step",
                StepState.COMPLETED,
                result_event_sequence=1,
                result_basis=StepResultBasis.SUPPORTED,
                supports=[support],
            )
            assert step.recorded is False
        refused = await narrow_decisions.record_decision(
            "citing",
            "choice",
            "the source stands",
            "It cites hidden work.",
            supports=[EventSupportInput(task_name="source", sequence=1)],
        )

        assert refused.error is WriteErrorCode.SUPPORT_EVENT_NOT_FOUND
        assert (await narrow.get_task("citing")).found is True
        assert (await narrow.list_steps("citing", StepState.COMPLETED)).steps == []

    @pytest.mark.parametrize("kind", ["decision", "event"])
    async def test_step_citing_hidden_work_hides_the_citing_task(
        self, store: GraphStore, project: str, documents, kind: str
    ) -> None:
        """A step that rests on an out-of-scope read hides its task."""
        history, _, source_id = await _hidden_source(store, project, documents)
        support = (
            DecisionSupportInput(decision_id=source_id)
            if kind == "decision"
            else EventSupportInput(task_name="source", sequence=1)
        )
        await history.create_task("citing", "Cite the source")
        await history.record_event("citing", EventKind.MESSAGE, payload="a result")

        step = await history.set_step(
            "citing",
            "step",
            StepState.COMPLETED,
            result_event_sequence=1,
            result_basis=StepResultBasis.SUPPORTED,
            supports=[support],
        )

        assert step.recorded is True
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep}),
        )
        assert (await narrow.get_task("citing")).found is False

    @pytest.mark.parametrize(
        "tool", ["fetch_event", "list_events", "get_decision", "list_support_history"]
    )
    async def test_history_text_read_by_the_agent_keeps_its_source_scope(
        self, store: GraphStore, project: str, documents, tool: str
    ) -> None:
        """An agent task that reads another task's history inherits its documents."""
        history, decisions, source_id = await _hidden_source(store, project, documents)
        await history.create_task("reader", "Read earlier work")
        tools, _ = make_core_tools(
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            scope=frozenset({documents.keep, documents.harbor}),
            task_name="reader",
            history=history,
            decisions=decisions,
            fetched_ids=[],
            fetched_outcomes=[],
            max_chars=12_000,
            max_tool_calls=30,
            retrieval_settings=RetrievalSettings(),
        )
        arguments = (
            {"task_name": "source", "sequence": 1}
            if tool == "fetch_event"
            else {"task_name": "source"}
            if tool == "list_events"
            else {"decision_id": source_id}
        )

        await {item.name: item for item in tools}[tool].ainvoke(arguments)

        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep}),
        )
        assert (await narrow.get_task("reader")).found is False

    @pytest.mark.parametrize("write", ["decision", "step"])
    async def test_citing_a_task_without_a_document_list_stays_hidden(
        self, store: GraphStore, project: str, documents, write: str
    ) -> None:
        """Unknown provenance carries over to the task that cites it."""
        await _hidden_source(store, project, documents)
        history = ConversationHistory(store, project_id=project, agent_id="agent")
        decisions = DecisionTraces(store, project_id=project, agent_id="agent")
        await store.execute_write(
            "MATCH (t:HistoryTask {_agrag_history_record: true, project_id: "
            "$project_id, "
            "name: 'source'}) REMOVE t.read_document_keys",
            {"project_id": project},
        )
        await history.create_task("citing", "Cite old work")
        await history.record_event("citing", EventKind.MESSAGE, payload="a result")
        support = EventSupportInput(task_name="source", sequence=1)

        if write == "decision":
            recorded = await decisions.record_decision(
                "citing", "choice", "it stands", "Old work.", supports=[support]
            )
            assert recorded.recorded is True
        else:
            step = await history.set_step(
                "citing",
                "step",
                StepState.COMPLETED,
                result_event_sequence=1,
                result_basis=StepResultBasis.SUPPORTED,
                supports=[support],
            )
            assert step.recorded is True

        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        assert (await narrow.get_task("citing")).found is False

    async def test_decision_resting_on_hidden_task_is_hidden_in_another_task(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """Citing a decision closes over the read keys of its owning task."""
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        decisions = DecisionTraces(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = DecisionTraces(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({documents.keep}),
        )
        await wide.create_task("source", "Read a document")
        await wide.record_event(
            "source",
            EventKind.MESSAGE,
            payload="read the harbor log",
            read_document_keys=[documents.harbor],
        )
        source = await decisions.record_decision(
            "source",
            "choice",
            "the harbor log was read",
            "It was read in the source task.",
            supports=[EventSupportInput(task_name="source", sequence=1)],
        )
        if source.decision is None:
            pytest.fail("Expected source.decision to be present")

        await wide.create_task("citing", "Cite the source decision")
        citing = await decisions.record_decision(
            "citing",
            "choice",
            "the source decision stands",
            "It cites the source task.",
            supports=[DecisionSupportInput(decision_id=str(source.decision.id))],
        )
        if citing.decision is None:
            pytest.fail("Expected citing.decision to be present")

        assert (await narrow.get_decision(citing.decision.id)).found is False

    async def test_task_without_document_list_shows_only_under_star(
        self, store: GraphStore, project: str
    ) -> None:
        """A task written without a document list is hidden under a narrow scope."""
        history = ConversationHistory(store, project_id=project, agent_id="agent")
        created = await history.create_task("legacy", "No document list")
        if created.task is None:
            pytest.fail("Expected created.task to be present")
        await store.execute_write(
            "MATCH (t:HistoryTask {_agrag_history_record: true, id: $task_id}) "
            "REMOVE t.read_document_keys",
            {"task_id": str(created.task.id)},
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="agent",
            scope=frozenset({"some-unmatched-key"}),
        )
        star = ConversationHistory(
            store, project_id=project, agent_id="agent", scope=frozenset({"*"})
        )
        assert (await narrow.get_task("legacy")).found is False
        assert (await star.get_task("legacy")).found is True

    async def test_readers_seeded_from_history_nodes_return_nothing(
        self, store: GraphStore, project: str
    ) -> None:
        """Traversal and relation-type listings from history ids are empty."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        task = await history.create_task("graph facts", "Stay out of the graph")
        event = await history.record_event(
            "graph facts", EventKind.MESSAGE, payload="hello"
        )
        step = await history.set_step(
            "graph facts",
            "one step",
            StepState.COMPLETED,
            result_event_sequence=1,
        )
        if task.task is None:
            pytest.fail("Expected task.task to be present")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        if step.step is None:
            pytest.fail("Expected step.step to be present")
        seeds = [str(task.task.id), str(event.event.id), str(step.step.id)]

        traversal, traversal_params = bfs_expand_query(depth=3, limit=50)
        neighbors = await store.execute_read(
            traversal, {**traversal_params, "seed_ids": seeds, "job_id": None}
        )
        relation_types = await store.execute_read(
            relationship_types_from_query(),
            {"seed_ids": seeds, "job_id": None},
        )
        identity_nodes = await store.execute_read(
            "UNWIND $ids AS id OPTIONAL MATCH (n:_Node {id: id}) "
            "RETURN count(n) AS found",
            {"ids": seeds},
        )

        assert neighbors == []
        assert relation_types == []
        assert identity_nodes == [{"found": 0}]

    async def test_generic_entity_labels_coexist_with_history_records(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """Shared event keys coexist while unrelated decision hits stay isolated."""
        suffix = uuid4().hex[:8]
        history = ConversationHistory(store, project_id=project, agent_id="agent")
        task_write = await history.create_task("coexist", "Check generic labels")
        if task_write.task is None:
            pytest.fail("Expected task_write.task to be present")
        event_entity = Entity(
            id=uuid4(),
            label="Event",
            name=f"knowledge event {suffix}",
            properties={"task_id": str(task_write.task.id), "sequence": 1},
        )
        decision_entity = Entity(
            id=uuid4(),
            label="Decision",
            name=f"knowledge decision {suffix}",
            properties={
                "conclusion": f"coexistence decision {suffix}",
                "rationale": f"knowledge rationale {suffix}",
            },
        )
        entity_ids = [str(event_entity.id), str(decision_entity.id)]
        try:
            await store.ensure_fulltext_index(label="Event", properties=["name"])
            await store.ensure_fulltext_index(label="Decision", properties=["name"])
            await store.upsert_nodes("Event", [event_entity.to_node_record()])

            event_write = await history.record_event(
                "coexist",
                EventKind.TOOL_RESULT,
                tool_name=f"knowledge event {suffix}",
                payload=f"history event {suffix}",
            )
            if event_write.event is None:
                pytest.fail("Expected event_write.event to be present")
            assert event_entity.properties["task_id"] == str(event_write.event.task_id)
            assert event_entity.properties["sequence"] == event_write.event.sequence

            decisions = DecisionTraces(store, project_id=project, agent_id="agent")
            decision_write = await decisions.record_decision(
                "coexist",
                "coexistence",
                f"coexistence decision {suffix}",
                f"history rationale {suffix}",
                supports=[
                    EventSupportInput(
                        task_name="coexist", sequence=event_write.event.sequence
                    )
                ],
            )
            if decision_write.decision is None:
                pytest.fail("Expected decision_write.decision to be present")
            await store.upsert_nodes("Decision", [decision_entity.to_node_record()])

            chunk_rows = await store.execute_read(
                "MATCH (d:_Node:Document {document_key: $document_key}) "
                "-[:HAS_PART]->(c:_Node:Chunk) RETURN c.id AS id LIMIT 1",
                {"document_key": documents.keep},
            )
            assert chunk_rows
            await store.execute_write(
                "MATCH (c:_Node {id: $chunk_id}), (e:_Node {id: $event_id}), "
                "(d:_Node {id: $decision_id}) "
                "CREATE (c)-[:MENTIONED_IN]->(e) "
                "CREATE (c)-[:MENTIONED_IN]->(d)",
                {
                    "chunk_id": chunk_rows[0]["id"],
                    "event_id": str(event_entity.id),
                    "decision_id": str(decision_entity.id),
                },
            )
            await await_indexes(store)

            event_entity_search = await entity_search(
                store,
                BagOfWordsEmbedder(),
                f"knowledge event {suffix}",
                scope=frozenset({documents.keep}),
                labels=["Event"],
                limit=5,
                mode=EvidenceSearchMode.LEXICAL,
            )
            decision_entity_search = await entity_search(
                store,
                BagOfWordsEmbedder(),
                f"knowledge decision {suffix}",
                scope=frozenset({documents.keep}),
                labels=["Decision"],
                limit=5,
                mode=EvidenceSearchMode.LEXICAL,
            )
            stored_events = await history.list_events("coexist")
            decision_search = await decisions.search_decisions(
                f"coexistence decision {suffix}"
            )
            decision_search_call = await store.fulltext_search_call(
                label="Decision", properties=["conclusion", "rationale"]
            )
            fulltext_hits = await store.execute_read(
                f"{decision_search_call.text} RETURN node.id AS id",
                {
                    **decision_search_call.params,
                    "fulltext_terms": f"coexistence decision {suffix}",
                    "k": 10,
                },
            )

            assert [hit.entity_id for hit in event_entity_search.hits] == [
                str(event_entity.id)
            ]
            assert [hit.entity_id for hit in decision_entity_search.hits] == [
                str(decision_entity.id)
            ]
            assert [event.id for event in stored_events.events] == [
                event_write.event.id
            ]
            assert str(decision_entity.id) in {row["id"] for row in fulltext_hits}
            assert [hit.decision.id for hit in decision_search] == [
                decision_write.decision.id
            ]
        finally:
            await store.execute_write(
                "MATCH (n) WHERE n.id IN $ids DETACH DELETE n", {"ids": entity_ids}
            )
