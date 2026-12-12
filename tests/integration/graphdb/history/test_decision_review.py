"""Exercise source-change review through Neo4j-backed public history operations."""

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.decision import (
    DecisionSupport,
    DecisionSupportInput,
    DocumentSupport,
    DocumentSupportInput,
    EventSupportInput,
    ReviewState,
)
from agrag.common.data_models.evidence import EvidenceSearchMode, FetchStatus
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.common.data_models.task import EventKind
from agrag.common.data_models.update_decision import UpdateDecision
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.decisions import DecisionTraces
from agrag.evidence import fetch_evidence, search_evidence
from agrag.history.tasks import ConversationHistory
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.common import text_sections
from tests.integration.retrieval.evidence._corpus import (
    HARBOR_TEXT,
    BagOfWordsEmbedder,
    make_document,
)


async def _record_document_decision(
    store, project, documents, task_name: str, document_key: str | None = None
):
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task(task_name, "decide from a document")
    await tasks.record_event(task_name, EventKind.NOTE, payload="review fixture")
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        "privacy" if document_key == documents.keep else "harbor",
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({document_key or documents.harbor}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store,
        [evidence_id],
        scope=frozenset({document_key or documents.harbor}),
        max_chars=500,
    )
    assert fetched.outcomes[0].status is FetchStatus.OK
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    result = await history.record_decision(
        task_name,
        f"choice-{task_name}",
        "use harbor",
        "document support",
        supports=[DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )
    assert result.recorded
    if result.decision is None:
        pytest.fail("Expected result.decision to be present")
    return history, result.decision


async def test_activation_flags_decisions_supported_by_changed_document(
    store, project, documents
):
    """Committed source changes flag every decision supporting that document."""
    history, affected = await _record_document_decision(
        store, project, documents, "affected"
    )
    _, second_decision = await _record_document_decision(
        store, project, documents, "unrelated", documents.keep
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )

    changed = await history.get_decision(affected.id)
    peer = await history.get_decision(second_decision.id)
    assert changed.decision.review_state is ReviewState.NEEDS_REVIEW
    assert changed.decision.review_reason.value == "source_changed"
    assert peer.decision.review_state is ReviewState.UNKNOWN
    await history.continue_decision_review(limit=10)
    peer = await history.get_decision(second_decision.id)
    assert peer.decision.review_state is ReviewState.CLEAR


async def test_purge_flags_decisions_supported_by_removed_document(
    store, project, documents
):
    """Purging a document flags its supported decisions and their dependents."""
    history, decision = await _record_document_decision(
        store, project, documents, "purged-source"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("purged-consumer", "depends on the source decision")
    event = await tasks.record_event(
        "purged-consumer", EventKind.NOTE, payload="decision fixture"
    )
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    dependent = await history.record_decision(
        "purged-consumer",
        "choice-purged-consumer",
        "follow the source",
        "explicit dependency",
        supports=[
            DecisionSupportInput(decision_id=str(decision.id)),
            EventSupportInput(
                task_name="purged-consumer", sequence=event.event.sequence
            ),
        ],
    )
    assert dependent.recorded
    if dependent.decision is None:
        pytest.fail("Expected dependent.decision to be present")

    await documents.graph.purge_document(documents.harbor)
    await history.continue_decision_review(limit=10)

    direct = await history.get_decision(decision.id)
    child = await history.get_decision(dependent.decision.id)
    assert direct.decision.review_state is ReviewState.NEEDS_REVIEW
    assert direct.decision.review_reason.value == "source_removed"
    assert child.decision.review_state is ReviewState.NEEDS_REVIEW
    assert child.decision.review_reason.value == "dependency_review"


async def test_review_propagates_to_explicitly_dependent_decisions(
    store, project, documents
):
    """A source change flags dependent decisions and refuses new dependencies."""
    history, parent = await _record_document_decision(
        store, project, documents, "parent"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("child", "depend on a decision")
    event = await tasks.record_event("child", EventKind.NOTE, payload="fixture")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    child_result = await history.record_decision(
        "child",
        "child-choice",
        "follow parent",
        "explicit dependency",
        supports=[
            DecisionSupportInput(decision_id=str(parent.id)),
            EventSupportInput(task_name="child", sequence=event.event.sequence),
        ],
    )
    assert child_result.recorded
    await documents.graph.add(
        documents=[make_document(documents.harbor, "Harbor replacement source.")]
    )
    child = await history.get_decision(child_result.decision.id)
    assert child.decision.review_state is ReviewState.UNKNOWN
    await tasks.create_task("late-child", "depend during review propagation")
    late_event = await tasks.record_event(
        "late-child", EventKind.NOTE, payload="fixture"
    )
    if late_event.event is None:
        pytest.fail("Expected late_event.event to be present")
    late_result = await history.record_decision(
        "late-child",
        "late-child-choice",
        "follow parent",
        "created during propagation",
        supports=[
            DecisionSupportInput(decision_id=str(parent.id)),
            EventSupportInput(
                task_name="late-child", sequence=late_event.event.sequence
            ),
        ],
    )
    assert late_result.error is WriteErrorCode.SUPPORT_NEEDS_REVIEW
    await history.continue_decision_review(limit=10)
    child = await history.get_decision(child_result.decision.id)
    assert child.decision.review_state is ReviewState.NEEDS_REVIEW
    assert child.decision.review_reason.value == "dependency_review"


async def test_rejecting_parent_makes_descendants_unknown_until_propagated(
    store, project, documents
):
    """Rejecting a parent queues transitive descendants in the same write."""
    history, parent = await _record_document_decision(
        store, project, documents, "reject-parent"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    previous = parent
    descendants = []
    for name in ("reject-child", "reject-grandchild"):
        await tasks.create_task(name, "depend on prior decision")
        event = await tasks.record_event(name, EventKind.NOTE, payload="fixture")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        result = await history.record_decision(
            name,
            name,
            "follow prior",
            "explicit dependency",
            supports=[
                DecisionSupportInput(decision_id=str(previous.id)),
                EventSupportInput(task_name=name, sequence=event.event.sequence),
            ],
        )
        assert result.recorded
        if result.decision is None:
            pytest.fail("Expected result.decision to be present")
        previous = result.decision
        descendants.append(previous)

    rejected = await history.reject_decision(parent.id, "no longer accepted")
    assert rejected.recorded
    assert (
        await history.get_decision(descendants[0].id)
    ).decision.review_state is ReviewState.UNKNOWN
    assert await history.continue_decision_review(limit=1) == 1
    assert (
        await history.get_decision(descendants[0].id)
    ).decision.review_state is ReviewState.NEEDS_REVIEW
    assert (
        await history.get_decision(descendants[1].id)
    ).decision.review_state is ReviewState.UNKNOWN
    await history.continue_decision_review(limit=10)
    assert (
        await history.get_decision(descendants[1].id)
    ).decision.review_state is ReviewState.NEEDS_REVIEW


async def test_superseding_parent_queues_dependent_without_migrating_support(
    store, project, documents
):
    """Supersession makes a child unknown and propagates review to it."""
    history, parent = await _record_document_decision(
        store, project, documents, "supersede-parent"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("supersede-child", "depend on the parent")
    event = await tasks.record_event(
        "supersede-child", EventKind.NOTE, payload="fixture"
    )
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    child = await history.record_decision(
        "supersede-child",
        "child-choice",
        "follow parent",
        "explicit dependency",
        supports=[
            DecisionSupportInput(decision_id=str(parent.id)),
            EventSupportInput(
                task_name="supersede-child", sequence=event.event.sequence
            ),
        ],
    )
    assert child.recorded
    if child.decision is None:
        pytest.fail("Expected child.decision to be present")
    evidence_id, fetched = await _current_harbor_support(store, documents)
    replacement = await history.supersede_decision(
        parent.id,
        "updated conclusion",
        "replacement rationale",
        reason="The decision changed.",
        supports=[DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )

    assert replacement.recorded
    if replacement.decision is None:
        pytest.fail("Expected replacement.decision to be present")
    assert (
        await history.get_decision(child.decision.id)
    ).decision.review_state is ReviewState.UNKNOWN
    assert await history.continue_decision_review(limit=10) >= 1
    current_child = await history.get_decision(child.decision.id)
    assert current_child.decision.review_state is ReviewState.NEEDS_REVIEW
    dependencies = [
        support.decision_id
        for support in child.decision.supports
        if isinstance(support, DecisionSupport)
    ]
    assert dependencies == [parent.id]
    assert replacement.decision.id not in dependencies


async def test_review_propagation_is_bounded_restartable_and_cycle_safe(
    store, project, documents
):
    """A ten-decision chain resumes in bounded batches and terminates on cycles."""
    history, parent = await _record_document_decision(
        store, project, documents, "chain-0"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    chain = [parent]
    for index in range(1, 10):
        name = f"chain-{index}"
        await tasks.create_task(name, "depend on previous decision")
        event = await tasks.record_event(name, EventKind.NOTE, payload="fixture")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        result = await history.record_decision(
            name,
            f"chain-choice-{index}",
            f"follow {index - 1}",
            "explicit dependency",
            supports=[
                DecisionSupportInput(decision_id=str(chain[-1].id)),
                EventSupportInput(task_name=name, sequence=event.event.sequence),
            ],
        )
        assert result.recorded
        if result.decision is None:
            pytest.fail("Expected result.decision to be present")
        chain.append(result.decision)

    await documents.graph.add(
        documents=[make_document(documents.harbor, "Harbor chain replacement.")]
    )
    assert await history.continue_decision_review(limit=3) == 3
    fourth = await history.get_decision(chain[4].id)
    assert fourth.decision.review_state is ReviewState.UNKNOWN
    assert await history.continue_decision_review(limit=3) == 3
    assert await history.continue_decision_review(limit=3) == 3
    assert await history.continue_decision_review(limit=3) == 1

    await store.execute_write(
        "MATCH (last:Decision {id: $last_id}), "
        "(first:Decision {id: $first_id}) "
        "CREATE (first)-[:DEPENDS_ON]->(last)",
        {"last_id": str(chain[-1].id), "first_id": str(chain[0].id)},
    )
    await store.execute_write(
        "MATCH (p:HistoryProject {project_id: $project_id}) "
        "MATCH (d:Decision) WHERE d.id IN $ids "
        "SET d.review_state = 'clear', d.review_reason = null, "
        "d.review_pending = false, p.review_epoch = p.review_epoch + 1 "
        "WITH p "
        "MATCH (first:Decision {id: $first_id}) "
        "SET first.review_state = 'needs_review', first.review_pending = true, "
        "p.review_incomplete = true",
        {
            "project_id": project,
            "ids": [str(decision.id) for decision in chain],
            "first_id": str(chain[0].id),
        },
    )
    assert await history.continue_decision_review(limit=3) == 3
    assert await history.continue_decision_review(limit=3) == 3
    assert await history.continue_decision_review(limit=3) == 3
    assert await history.continue_decision_review(limit=3) == 1
    assert await history.continue_decision_review(limit=3) == 0
    for decision in chain:
        assert (
            await history.get_decision(decision.id)
        ).decision.review_state is ReviewState.NEEDS_REVIEW


async def test_review_lists_are_project_scoped_and_bounded(
    store, project, other_project, documents
):
    """Review listing reports flagged decisions of this project only, within limit."""
    history, decision = await _record_document_decision(
        store, project, documents, "review-list"
    )
    assert decision.review_state is ReviewState.CLEAR
    result = await history.list_decisions_for_review(limit=1)
    assert result.decision_count == 0
    assert result.decisions == []

    _, second = await _record_document_decision(
        store, project, documents, "review-list-second"
    )
    other_history, other = await _record_document_decision(
        store, other_project, documents, "review-list-other"
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    page = await history.list_decisions_for_review(limit=1)
    assert page.decision_count == 2
    assert page.truncated is True
    assert len(page.decisions) == 1
    assert page.decisions[0].id in {decision.id, second.id}
    assert page.next_offset == 1
    next_page = await history.list_decisions_for_review(limit=1, offset=1)
    assert len(next_page.decisions) == 1
    assert next_page.decisions[0].id != page.decisions[0].id
    assert next_page.truncated is False
    assert next_page.next_offset is None
    full = await history.list_decisions_for_review(limit=5)
    assert full.decision_count == 2
    assert full.truncated is False
    assert {listed.id for listed in full.decisions} == {decision.id, second.id}
    other_list = await other_history.list_decisions_for_review(limit=5)
    assert [listed.id for listed in other_list.decisions] == [other.id]


async def _current_harbor_support(store, documents, query: str = "harbor"):
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        query,
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({documents.harbor}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store, [evidence_id], scope=frozenset({documents.harbor}), max_chars=500
    )
    assert fetched.outcomes[0].status is FetchStatus.OK
    return evidence_id, fetched


async def test_reaffirm_without_current_fetch_fails_and_keeps_flag(
    store, project, documents
):
    """Reaffirming a changed document needs a fetch of its current version."""
    history, decision = await _record_document_decision(
        store, project, documents, "reaffirm-unfetched"
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    await history.continue_decision_review(limit=10)
    result = await history.reaffirm_decision(
        decision.id, [decision.supports[0]], fetched_evidence=[]
    )
    assert result.recorded is False
    assert result.error is WriteErrorCode.CANNOT_REVALIDATE
    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW


async def test_reaffirm_of_removed_document_fails_even_with_ok_fetch(
    store, project, documents
):
    """A soft-deleted document cannot be revalidated from any fetch of its text."""
    history, decision = await _record_document_decision(
        store, project, documents, "reaffirm-removed"
    )
    earlier = await fetch_evidence(
        store,
        [decision.supports[0].evidence_id],
        scope=frozenset({documents.harbor}),
        max_chars=500,
    )
    assert earlier.outcomes[0].status is FetchStatus.OK
    await documents.graph.delete_document(documents.harbor)
    later = await fetch_evidence(
        store,
        [decision.supports[0].evidence_id],
        scope=frozenset({documents.harbor}),
        max_chars=500,
    )
    for fetched in (earlier, later):
        result = await history.reaffirm_decision(
            decision.id, [decision.supports[0]], fetched_evidence=fetched.outcomes
        )
        assert result.error is WriteErrorCode.CANNOT_REVALIDATE
    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW
    assert current.decision.review_reason.value == "source_removed"


async def test_reaffirm_with_current_fetch_clears_flag_and_records_reviewer(
    store, project, documents
):
    """Reaffirming with the current version clears the flag and keeps the reviewer."""
    history, decision = await _record_document_decision(
        store, project, documents, "reaffirm-clear"
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    await history.continue_decision_review(limit=10)
    evidence_id, fetched = await _current_harbor_support(store, documents)
    reviewer = DecisionTraces(store, project_id=project, agent_id="reviewer")
    result = await reviewer.reaffirm_decision(
        decision.id,
        [DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
        request_id="reaffirm-clear-1",
    )
    assert result.recorded
    if result.decision is None:
        pytest.fail("Expected result.decision to be present")
    assert result.decision.review_state is ReviewState.CLEAR
    assert result.decision.review_reason is None
    [current_support] = result.decision.supports
    if not isinstance(current_support, DocumentSupport):
        pytest.fail("The reaffirmed decision must cite a document")
    assert current_support.evidence_id == evidence_id
    assert current_support.content_hash == fetched.outcomes[0].content_hash
    first_page = await reviewer.list_support_history(decision.id, limit=1)
    assert first_page.truncated
    if first_page.next_after_ordinal is None:
        pytest.fail("Expected first_page.next_after_ordinal to be present")
    historical = first_page.supports[0]
    if not isinstance(historical, DocumentSupport):
        pytest.fail("The support history must retain the original document citation")
    [original_support] = decision.supports
    if not isinstance(original_support, DocumentSupport):
        pytest.fail("The original decision must cite a document")
    assert historical.evidence_id == original_support.evidence_id
    assert not historical.current
    assert historical.reviewed_by == "reviewer"
    assert historical.review_explanation == "Reaffirmed after review."
    next_page = await reviewer.list_support_history(
        decision.id, after_ordinal=first_page.next_after_ordinal, limit=1
    )
    [retained_current] = next_page.supports
    if not isinstance(retained_current, DocumentSupport):
        pytest.fail("The support history must include the new document citation")
    assert retained_current.current
    assert retained_current.evidence_id == current_support.evidence_id
    retry = await reviewer.reaffirm_decision(
        decision.id,
        [DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
        request_id="reaffirm-clear-1",
    )
    assert retry == result
    events = await ConversationHistory(
        store, project_id=project, agent_id="agent"
    ).list_events("reaffirm-clear")
    assert events.events[-1].kind is EventKind.NOTE
    assert events.events[-1].author == "reviewer"


async def test_reaffirming_parent_leaves_dependent_child_flagged(
    store, project, documents
):
    """Reaffirming a decision leaves the flags of its dependents in place."""
    history, parent = await _record_document_decision(
        store, project, documents, "parent-reaffirm"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("child-reaffirm", "depend on a decision")
    event = await tasks.record_event(
        "child-reaffirm", EventKind.NOTE, payload="fixture"
    )
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    child = await history.record_decision(
        "child-reaffirm",
        "child-reaffirm-choice",
        "follow parent",
        "explicit dependency",
        supports=[
            DecisionSupportInput(decision_id=str(parent.id)),
            EventSupportInput(
                task_name="child-reaffirm", sequence=event.event.sequence
            ),
        ],
    )
    assert child.recorded
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    await history.continue_decision_review(limit=10)
    evidence_id, fetched = await _current_harbor_support(store, documents)
    result = await history.reaffirm_decision(
        parent.id,
        [DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )
    assert result.decision.review_state is ReviewState.CLEAR
    await history.continue_decision_review(limit=10)
    current_child = await history.get_decision(child.decision.id)
    assert current_child.decision.review_state is ReviewState.NEEDS_REVIEW
    assert current_child.decision.review_reason.value == "dependency_review"


async def test_reaffirm_is_refused_while_a_dependency_needs_review(
    store, project, documents
):
    """A dependent cannot be reaffirmed until the decision it depends on is resolved."""
    history, parent = await _record_document_decision(
        store, project, documents, "parent-blocked"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("child-blocked", "depend on a decision")
    event = await tasks.record_event("child-blocked", EventKind.NOTE, payload="fixture")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    child = await history.record_decision(
        "child-blocked",
        "child-blocked-choice",
        "follow parent",
        "explicit dependency",
        supports=[
            DecisionSupportInput(decision_id=str(parent.id)),
            EventSupportInput(task_name="child-blocked", sequence=event.event.sequence),
        ],
    )
    assert child.recorded
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    await history.continue_decision_review(limit=10)
    blocked = await history.reaffirm_decision(
        child.decision.id, [], fetched_evidence=[]
    )
    assert blocked.recorded is False
    assert blocked.error is WriteErrorCode.CANNOT_REVALIDATE
    current = await history.get_decision(child.decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW

    evidence_id, fetched = await _current_harbor_support(store, documents)
    parent_result = await history.reaffirm_decision(
        parent.id,
        [DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )
    assert parent_result.recorded
    child_result = await history.reaffirm_decision(
        child.decision.id, [], fetched_evidence=[]
    )
    assert child_result.recorded
    assert child_result.decision.review_state is ReviewState.CLEAR


async def test_propagation_reaches_clear_dependents_of_flagged_decisions(
    store, project, documents
):
    """Propagation reaches the dependents of a dependent that is already flagged."""
    history, parent = await _record_document_decision(
        store, project, documents, "queue-parent"
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    chain = [parent]
    for name in ("queue-child", "queue-grandchild"):
        await tasks.create_task(name, "depend on previous decision")
        event = await tasks.record_event(name, EventKind.NOTE, payload="fixture")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        result = await history.record_decision(
            name,
            f"{name}-choice",
            "follow previous",
            "explicit dependency",
            supports=[
                DecisionSupportInput(decision_id=str(chain[-1].id)),
                EventSupportInput(task_name=name, sequence=event.event.sequence),
            ],
        )
        assert result.recorded
        if result.decision is None:
            pytest.fail("Expected result.decision to be present")
        chain.append(result.decision)
    child, grandchild = chain[1], chain[2]
    await documents.graph.add(
        documents=[make_document(documents.harbor, "Harbor queue replacement.")]
    )
    await history.continue_decision_review(limit=10)
    assert (
        await history.get_decision(grandchild.id)
    ).decision.review_state is ReviewState.NEEDS_REVIEW

    await store.execute_write(
        "MATCH (d:Decision {id: $id}) "
        "SET d.review_state = 'clear', d.review_reason = null",
        {"id": str(grandchild.id)},
    )
    await store.execute_write(
        "MATCH (p:HistoryProject {project_id: $project_id}) "
        "MATCH (d:Decision {id: $id}) "
        "SET d.review_pending = true, p.review_incomplete = true, "
        "p.review_epoch = p.review_epoch + 1",
        {"project_id": project, "id": str(parent.id)},
    )
    assert (
        await history.get_decision(child.id)
    ).decision.review_state is ReviewState.NEEDS_REVIEW
    assert await history.continue_decision_review(limit=10) >= 1
    assert (
        await history.get_decision(grandchild.id)
    ).decision.review_state is ReviewState.NEEDS_REVIEW


async def test_revert_to_recorded_content_keeps_flag(store, project, documents):
    """A document that returns to its recorded hash does not clear the flag."""
    history, decision = await _record_document_decision(
        store, project, documents, "revert"
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    await documents.graph.add(documents=[make_document(documents.harbor, HARBOR_TEXT)])
    await history.continue_decision_review(limit=10)
    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW
    assert current.decision.review_reason.value == "source_changed"


async def _fetch_current_passage(store, document_key: str, query: str):
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        query,
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({document_key}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store, [evidence_id], scope=frozenset({document_key}), max_chars=500
    )
    assert fetched.outcomes[0].status is FetchStatus.OK
    return evidence_id, fetched.outcomes


async def _record_citing_harbor_and_reading_keep(
    store, project, documents, task_name: str
):
    cited_id, cited = await _fetch_current_passage(store, documents.harbor, "harbor")
    _, consulted = await _fetch_current_passage(store, documents.keep, "privacy")
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task(task_name, "decide from two documents")
    await tasks.record_event(task_name, EventKind.NOTE, payload="review fixture")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    result = await history.record_decision(
        task_name,
        f"choice-{task_name}",
        "use harbor",
        "harbor support, keep read",
        supports=[DocumentSupportInput(evidence_id=cited_id)],
        fetched_evidence=[*cited, *consulted],
    )
    assert result.recorded
    if result.decision is None:
        pytest.fail("Expected result.decision to be present")
    return history, result.decision


async def test_change_to_read_but_uncited_document_flags_decision(
    store, project, documents
):
    """A decision flags when a document it read changes, even if it did not cite it."""
    history, consulting = await _record_citing_harbor_and_reading_keep(
        store, project, documents, "consulting"
    )
    _, harbor_only = await _record_document_decision(
        store, project, documents, "harbor-only"
    )
    await documents.graph.add(
        documents=[make_document(documents.keep, "Keep privacy notice revised.")]
    )

    flagged = await history.get_decision(consulting.id)
    assert flagged.decision.review_state is ReviewState.NEEDS_REVIEW
    assert flagged.decision.review_reason.value == "consulted_source_changed"
    await history.continue_decision_review(limit=10)
    unaffected = await history.get_decision(harbor_only.id)
    assert unaffected.decision.review_state is ReviewState.CLEAR


async def test_reaffirming_cited_source_drops_read_only_documents(
    store, project, documents
):
    """Reaffirming clears the flag and stops tracking documents that were only read."""
    history, decision = await _record_citing_harbor_and_reading_keep(
        store, project, documents, "reaffirm-consulted"
    )
    await documents.graph.add(
        documents=[make_document(documents.keep, "Keep privacy notice revised.")]
    )
    await history.continue_decision_review(limit=10)
    flagged = await history.get_decision(decision.id)
    assert flagged.decision.review_reason.value == "consulted_source_changed"

    evidence_id, fetched = await _current_harbor_support(store, documents)
    reaffirmed = await history.reaffirm_decision(
        decision.id,
        [DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )
    assert reaffirmed.recorded
    assert reaffirmed.decision.review_state is ReviewState.CLEAR
    await documents.graph.add(
        documents=[make_document(documents.keep, "Keep privacy notice revised twice.")]
    )
    await history.continue_decision_review(limit=10)
    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.CLEAR


async def test_recording_after_read_document_changed_flags_decision(
    store, project, documents
):
    """A decision recorded after a document it read changed is flagged on arrival."""
    cited_id, cited = await _fetch_current_passage(store, documents.harbor, "harbor")
    _, consulted = await _fetch_current_passage(store, documents.keep, "privacy")
    await documents.graph.add(
        documents=[make_document(documents.keep, "Keep privacy notice revised.")]
    )
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("late-record", "decide after a read source changed")
    await tasks.record_event("late-record", EventKind.NOTE, payload="review fixture")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    result = await history.record_decision(
        "late-record",
        "choice-late-record",
        "use harbor",
        "harbor support, keep read",
        supports=[DocumentSupportInput(evidence_id=cited_id)],
        fetched_evidence=[*cited, *consulted],
    )
    assert result.recorded
    if result.decision is None:
        pytest.fail("Expected result.decision to be present")
    assert result.decision.review_state is ReviewState.NEEDS_REVIEW
    if result.decision.review_reason is None:
        pytest.fail("Expected result.decision.review_reason to be present")
    assert result.decision.review_reason.value == "consulted_source_changed"
    assert result.warnings == ["consulted_source_changed"]


async def test_read_only_change_keeps_reason_of_cited_change(store, project, documents):
    """A later change to a read-only document keeps a cited change's reason."""
    history, decision = await _record_citing_harbor_and_reading_keep(
        store, project, documents, "reason-kept"
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    await documents.graph.add(
        documents=[make_document(documents.keep, "Keep privacy notice revised.")]
    )

    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW
    assert current.decision.review_reason.value == "source_changed"


def _policy_markdown(
    *, status: str = "draft", title: str = "Harbor policy", body: str | None = None
) -> str:
    body = body or "Harbor pier inspections happen every spring."
    return f"---\ntitle: {title}\nstatus: {status}\n---\n\n{body}\n"


async def _open_chunk_ids(store, document_key: str) -> set[str]:
    rows = await store.execute_read(
        "MATCH (d:Document {document_key: $key})-[p:HAS_PART]->(c:Chunk) "
        "WHERE p.invalid_at IS NULL RETURN c.id AS id",
        {"key": document_key},
    )
    return {row["id"] for row in rows}


async def _activation_sequence(store, document_key: str) -> int:
    rows = await store.execute_read(
        "MATCH (d:Document {document_key: $key}) "
        "RETURN d.activation_sequence AS sequence",
        {"key": document_key},
    )
    return rows[0]["sequence"]


async def test_front_matter_only_reingest_flags_cited_decision_with_header_changes(
    store, project, documents, tmp_path
):
    """A front matter change flags the decision and keeps its chunks in place."""
    key = documents.key("policy")
    source = tmp_path / "policy.md"
    await documents.graph.add(
        documents=[make_document(key, "Placeholder harbor seed text.")]
    )
    source.write_text(_policy_markdown(status="draft"))
    await documents.graph.update(key, sources=source)
    history, decision = await _record_document_decision(
        store, project, documents, "header-review", key
    )
    chunks_before = await _open_chunk_ids(store, key)
    sequence_before = await _activation_sequence(store, key)

    source.write_text(_policy_markdown(status="final"))
    result = await documents.graph.update(key, sources=source)

    assert result.decision is UpdateDecision.METADATA_ONLY
    assert await _activation_sequence(store, key) == sequence_before
    assert await _open_chunk_ids(store, key) == chunks_before
    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW
    assert current.decision.review_reason.value == "source_metadata_changed"
    status_change = current.decision.source_header_changes.changes["status"]
    assert (status_change.old, status_change.new) == ("draft", "final")

    source.write_text(
        _policy_markdown(
            status="final", body="Harbor pier inspections happen every autumn."
        )
    )
    await documents.graph.update(key, sources=source)

    current = await history.get_decision(decision.id)
    assert current.decision.review_reason.value == "source_changed"
    assert current.decision.source_header_changes is None


async def test_title_only_front_matter_change_flags_cited_decision(
    store, project, documents, tmp_path
):
    """A title change in front matter alone flags the decision."""
    key = documents.key("titled")
    source = tmp_path / "titled.md"
    await documents.graph.add(
        documents=[make_document(key, "Placeholder harbor seed text.")]
    )
    source.write_text(_policy_markdown(title="Harbor policy"))
    await documents.graph.update(key, sources=source)
    history, decision = await _record_document_decision(
        store, project, documents, "title-review", key
    )

    source.write_text(_policy_markdown(title="Harbor policy, revised"))
    result = await documents.graph.update(key, sources=source)

    assert result.decision is UpdateDecision.METADATA_ONLY
    current = await history.get_decision(decision.id)
    assert current.decision.review_reason.value == "source_metadata_changed"
    title_change = current.decision.source_header_changes.changes["title"]
    assert (title_change.old, title_change.new) == (
        "Harbor policy",
        "Harbor policy, revised",
    )


async def test_file_name_change_flags_cited_decision_with_basename_only(
    store, project, documents, tmp_path
):
    """A client-work file rename flags the decision with only the basenames."""
    schema = GraphSchema(
        name="history",
        version="1",
        entities=[
            EntityType(label="Event", description="A generic knowledge event."),
            EntityType(label="Topic", description="A generic topic."),
        ],
        relations=[],
    )
    graph = await Graph.open(
        schema=schema,
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extraction_settings=ExtractionSettings(mode="llm", client_work=True),
        chunker=Chunker(size=60),
        max_llm_pairs=0,
        close_stores_on_error=False,
    )
    source = tmp_path / "HR-56-policy.md"
    renamed_source = tmp_path / "HR-57-policy.md"
    text = "# Harbor Policy\n\n" + HARBOR_TEXT
    source.write_text(text, encoding="utf-8")
    renamed_source.write_text(text, encoding="utf-8")
    await graph.add(sources=str(source))
    history, decision = await _record_document_decision(
        store, project, documents, "filename-review", str(source)
    )

    result = await graph.update(str(source), sources=str(renamed_source))

    assert result.decision is UpdateDecision.IN_PLACE
    current = await history.get_decision(decision.id)
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW
    assert current.decision.review_reason.value == "source_metadata_changed"
    filename_change = current.decision.source_header_changes.changes["file_name"]
    assert (filename_change.old, filename_change.new) == (
        "HR-56-policy.md",
        "HR-57-policy.md",
    )
    rows = await store.execute_read(
        "MATCH (d:Document {document_key: $key}) RETURN d.uri AS uri",
        {"key": str(source)},
    )
    assert rows[0]["uri"] == str(renamed_source)


async def test_removed_front_matter_title_keeps_built_in_title_change(
    store, project, documents, tmp_path
):
    """A removed metadata title does not replace the built-in title change."""
    key = documents.key("collision")
    source = tmp_path / "collision.md"
    body = "# Lighthouse policy\n\nHarbor pier inspections happen every spring."
    await documents.graph.add(
        documents=[make_document(key, "Placeholder harbor seed text.")]
    )
    source.write_text(_policy_markdown(title="Harbor policy", body=body))
    await documents.graph.update(key, sources=source)
    history, decision = await _record_document_decision(
        store, project, documents, "title-collision", key
    )

    source.write_text(f"---\nstatus: draft\n---\n\n{body}\n")
    result = await documents.graph.update(key, sources=source)

    assert result.decision is UpdateDecision.METADATA_ONLY
    current = await history.get_decision(decision.id)
    assert current.decision.review_reason.value == "source_metadata_changed"
    changes = current.decision.source_header_changes.changes
    title_change = changes["title"]
    assert (title_change.old, title_change.new) == (
        "Harbor policy",
        "Lighthouse policy",
    )
    metadata_change = changes["metadata.title"]
    assert (metadata_change.old, metadata_change.new) == ("Harbor policy", None)


async def test_inline_update_keeps_stored_title_outside_review_diff(
    store, project, documents
):
    """An inline metadata-only update keeps a stored title it does not compare."""
    key = documents.key("inline-title")
    document = make_document(key, HARBOR_TEXT).model_copy(
        update={
            "title": "Harbor maintenance log",
            "loader_name": "text",
            "metadata": {"status": "draft"},
            "sections": text_sections(HARBOR_TEXT),
        }
    )
    await documents.graph.add(documents=[document])
    history, decision = await _record_document_decision(
        store, project, documents, "inline-title", key
    )

    result = await documents.graph.update(key, text=HARBOR_TEXT)

    assert result.decision is UpdateDecision.METADATA_ONLY
    rows = await store.execute_read(
        "MATCH (d:Document {document_key: $key}) RETURN d.title AS title",
        {"key": key},
    )
    assert rows[0]["title"] == "Harbor maintenance log"
    current = await history.get_decision(decision.id)
    assert current.decision.review_reason.value == "source_metadata_changed"
    changes = current.decision.source_header_changes.changes
    assert "title" not in changes
    status_change = changes["status"]
    assert (status_change.old, status_change.new) == ("draft", None)
