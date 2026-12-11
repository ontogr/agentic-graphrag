"""Decision writes, source supports, project scope and precedent reads."""

import asyncio
from datetime import UTC, datetime

import pytest

from agrag.common.data_models.decision import (
    DecisionState,
    DecisionSupportInput,
    DocumentSupport,
    DocumentSupportInput,
    EventSupportInput,
    ReviewState,
)
from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    FetchStatus,
    VersionStatus,
)
from agrag.common.data_models.task import EventKind
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.decisions import DecisionTraces, decision_revision
from agrag.evidence import fetch_evidence, search_evidence
from agrag.history.retention import HistoryRetention
from agrag.history.tasks import ConversationHistory
from tests.integration.retrieval.evidence._corpus import (
    HARBOR_SENTENCE,
    HARBOR_TEXT,
    HARBOR_TEXT_V2,
    BagOfWordsEmbedder,
    make_document,
    span_evidence_id,
)


@pytest.mark.parametrize(
    "support_case", ["no_support", "not_fetched", "malformed", "foreign_event"]
)
async def test_refuses_decisions_without_project_scoped_fetched_support(
    store, project, other_project, support_case
):
    """A decision cannot cite absent or out-of-project evidence."""
    task_history = ConversationHistory(store, project_id=project, agent_id="agent")
    await task_history.create_task("task", "goal")
    decisions = DecisionTraces(store, project_id=project, agent_id="agent")
    if support_case == "no_support":
        supports, fetched = [], []
    elif support_case == "malformed":
        supports, fetched = [DocumentSupportInput(evidence_id="ev1:s:bad")], []
    elif support_case == "not_fetched":
        supports = [
            DocumentSupportInput(
                evidence_id="ev1:s:00000000-0000-0000-0000-000000000001:"
                "0123456789abcdef:1-2"
            )
        ]
        fetched = []
    else:
        foreign = ConversationHistory(store, project_id=other_project, agent_id="agent")
        await foreign.create_task("foreign", "goal")
        event = await foreign.record_event("foreign", EventKind.NOTE, payload="source")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        supports = [
            EventSupportInput(task_name="foreign", sequence=event.event.sequence)
        ]
        fetched = []

    result = await decisions.record_decision(
        "task",
        "choice",
        "answer",
        "reason",
        supports=supports,
        fetched_evidence=fetched,
    )

    expected = {
        "no_support": WriteErrorCode.SUPPORT_REQUIRED,
        "not_fetched": WriteErrorCode.SUPPORT_NOT_FETCHED,
        "malformed": WriteErrorCode.SUPPORT_MALFORMED,
        "foreign_event": WriteErrorCode.SUPPORT_EVENT_NOT_FOUND,
    }[support_case]
    assert not result.recorded
    assert result.error is expected


async def test_decisions_require_fetched_documents_and_support_events(
    store, project, documents
):
    """Stored records retain typed source links and currency at write time."""
    task = ConversationHistory(store, project_id=project, agent_id="agent")
    await task.create_task("analysis", "choose a harbor")
    event = await task.record_event("analysis", EventKind.NOTE, payload="checked log")
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        "harbor",
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({documents.harbor}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store, [evidence_id], scope=frozenset({documents.harbor}), max_chars=500
    )
    assert fetched.outcomes[0].status is FetchStatus.OK
    history = DecisionTraces(store, project_id=project, agent_id="agent")

    if event.event is None:
        pytest.fail("Expected event.event to be present")
    recorded = await history.record_decision(
        "analysis",
        "port",
        "Use the north harbor",
        "The log names it.",
        supports=[
            DocumentSupportInput(evidence_id=evidence_id),
            EventSupportInput(task_name="analysis", sequence=event.event.sequence),
        ],
        fetched_evidence=fetched.outcomes,
        assumptions=["The log is current"],
        open_questions=["Is access still open?"],
    )

    assert recorded.recorded
    if recorded.decision is None:
        pytest.fail("Expected recorded.decision to be present")
    assert recorded.decision.author == "agent"
    assert recorded.decision.assumptions == ["The log is current"]
    assert [support.kind.value for support in recorded.decision.supports] == [
        "document",
        "event",
    ]
    assert recorded.decision.review_state is ReviewState.CLEAR


async def test_supersede_reject_search_conflicts_and_task_view(store, project):
    """Supersession keeps history; searches expose precedents, not applicability."""
    task = ConversationHistory(store, project_id=project, agent_id="agent")
    await task.create_task("first", "choose a route")
    await task.create_task("second", "choose a route")
    first = await task.record_event("first", EventKind.NOTE, payload="checked")
    second = await task.record_event("second", EventKind.NOTE, payload="checked")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    first_event = first.event or pytest.fail("The first note was not recorded")
    second_event = second.event or pytest.fail("The second note was not recorded")

    def supports(sequence: int, name: str) -> list[EventSupportInput]:
        return [EventSupportInput(task_name=name, sequence=sequence)]

    original = await history.record_decision(
        "first",
        "route",
        "north",
        "reason",
        supports=supports(first_event.sequence, "first"),
    )
    refused = await history.record_decision(
        "first",
        "route",
        "south",
        "reason",
        supports=supports(first_event.sequence, "first"),
    )
    assert refused.error is WriteErrorCode.CHOICE_EXISTS
    original_decision = original.decision or pytest.fail(
        "The original decision is missing"
    )
    empty_replacement = await history.supersede_decision(
        original_decision.id,
        "south",
        "new evidence",
        reason="route closed",
        supports=[],
    )
    assert empty_replacement.error is WriteErrorCode.SUPPORT_REQUIRED
    unchanged = (
        await history.get_decision(original_decision.id)
    ).decision or pytest.fail(
        "The original decision disappeared after the rejected replacement"
    )
    assert unchanged.state is DecisionState.ACTIVE
    replacement = await history.supersede_decision(
        original_decision.id,
        "south",
        "new evidence",
        reason="route closed",
        supports=supports(first_event.sequence, "first"),
    )
    other = await history.record_decision(
        "second",
        "route",
        "north",
        "reason",
        supports=supports(second_event.sequence, "second"),
    )
    search = await history.search_decisions('"north"')
    if not store.fulltext_uses_plain_terms:
        assert await history.search_decisions('"north" AND "missing"') == []
    conflicts = await history.list_conflicts()
    view = await task.get_task("first")
    before = datetime.now(UTC)
    other_decision = other.decision or pytest.fail("The second decision is missing")
    rejected = await history.reject_decision(other_decision.id, "withdrawn")
    after = datetime.now(UTC)

    replacement_decision = replacement.decision or pytest.fail(
        "The replacement is missing"
    )
    assert replacement_decision.revision == 2
    superseded = (
        await history.get_decision(original_decision.id)
    ).decision or pytest.fail("The original decision disappeared after supersession")
    assert superseded.state is DecisionState.SUPERSEDED
    assert {hit.decision.task_name for hit in search} == {"second"}
    assert search[0].task_goal == "choose a route"
    assert conflicts.groups[0].choice_key == "route"
    task_view = view.view or pytest.fail("The original task is missing")
    assert [d.id for d in task_view.decisions] == [replacement_decision.id]
    rejected_decision = rejected.decision or pytest.fail(
        "The rejected decision is missing"
    )
    assert rejected_decision.state is DecisionState.REJECTED
    rejected_at = rejected_decision.rejected_at or pytest.fail(
        "The rejection time is missing"
    )
    assert before <= rejected_at <= after
    # Superseded and rejected decisions no longer conflict with the active one.
    assert (await history.list_conflicts()).groups == []


async def test_concurrent_same_choice_records_only_one_active_decision(store, project):
    """Concurrent first writes serialize on the task before checking choices."""
    task = ConversationHistory(store, project_id=project, agent_id="agent")
    await task.create_task("choice", "choose")
    event = await task.record_event("choice", EventKind.NOTE, payload="source")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    support = [EventSupportInput(task_name="choice", sequence=event.event.sequence)]

    results = await asyncio.gather(
        history.record_decision("choice", "route", "north", "reason", supports=support),
        history.record_decision("choice", "route", "south", "reason", supports=support),
    )

    assert sum(result.recorded for result in results) == 1
    assert [result.error for result in results if not result.recorded] == [
        WriteErrorCode.CHOICE_EXISTS
    ]


async def test_request_replay_returns_same_record_and_rejects_changed_payload(
    store, project
):
    """A request id replays its result but cannot name another payload."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("replay", "choose")
    event = await tasks.record_event("replay", EventKind.NOTE, payload="source")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    kwargs = {
        "supports": [
            EventSupportInput(task_name="replay", sequence=event.event.sequence)
        ],
        "request_id": "record-once",
    }

    first = await history.record_decision("replay", "route", "north", "why", **kwargs)
    replay = await history.record_decision("replay", "route", "north", "why", **kwargs)
    changed = await history.record_decision("replay", "route", "south", "why", **kwargs)

    assert replay == first
    assert not changed.recorded
    assert changed.error is WriteErrorCode.REQUEST_ID_REUSED
    assert len((await history.list_decisions("replay")).page.decisions) == 1


async def test_concurrent_reject_and_supersede_have_one_winner(store, project):
    """Reject and supersede serialize through the task before decision state."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("lifecycle", "choose")
    event = await tasks.record_event("lifecycle", EventKind.NOTE, payload="source")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    support = [EventSupportInput(task_name="lifecycle", sequence=event.event.sequence)]
    original = await history.record_decision(
        "lifecycle", "route", "north", "why", supports=support
    )

    if original.decision is None:
        pytest.fail("Expected original.decision to be present")
    rejected, superseded = await asyncio.gather(
        history.reject_decision(original.decision.id, "withdrawn"),
        history.supersede_decision(
            original.decision.id,
            "south",
            "new reason",
            reason="route changed",
            supports=support,
        ),
    )

    assert sum((rejected.recorded, superseded.recorded)) == 1
    history_page = await history.list_decisions("lifecycle")
    assert (
        history_page.page.decision_count == 2
        if superseded.recorded
        else history_page.page.decision_count == 1
    )


async def test_rejection_refuses_a_decision_changed_after_approval(store, project):
    """A rejection approved for an older decision state changes nothing."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("source", "source work")
    await tasks.create_task("consumer", "consumer work")
    event = await tasks.record_event("source", EventKind.NOTE, payload="private text")
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    recorded = await history.record_decision(
        "consumer",
        "route",
        "north",
        "why",
        supports=[EventSupportInput(task_name="source", sequence=event.event.sequence)],
    )
    if recorded.decision is None:
        pytest.fail("Expected recorded.decision to be present")
    approved = decision_revision(await history.get_decision(recorded.decision.id))
    await HistoryRetention(store, project, "agent").redact_event(str(event.event.id))

    result = await history.reject_decision(
        recorded.decision.id, "withdrawn", expected_revision=approved
    )
    current = await history.get_decision(recorded.decision.id)

    assert not result.recorded
    assert result.error is WriteErrorCode.REVISION_CHANGED
    if current.decision is None:
        pytest.fail("Expected current.decision to be present")
    assert current.decision.state is DecisionState.ACTIVE
    assert current.decision.review_state is ReviewState.NEEDS_REVIEW


async def test_lists_are_capped_and_resume_keeps_older_active_decision(store, project):
    """History caps report totals while resume finds active older records."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("bounded", "choose")
    event = await tasks.record_event("bounded", EventKind.NOTE, payload="source")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    support = [EventSupportInput(task_name="bounded", sequence=event.event.sequence)]
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    first = await history.record_decision(
        "bounded", "choice-0", "v", "r", supports=support
    )
    for index in range(1, 21):
        result = await history.record_decision(
            "bounded", f"choice-{index}", "v", "r", supports=support
        )
        assert result.recorded
        if result.decision is None:
            pytest.fail("Expected result.decision to be present")
        rejected = await history.reject_decision(result.decision.id, "closed")
        assert rejected.recorded

    history_page = await history.list_decisions("bounded")
    active_page = await history.list_decisions("bounded", include_history=False)
    resumed = await tasks.get_task("bounded")

    assert history_page.page.decision_count == 21
    assert len(history_page.page.decisions) == 20
    assert history_page.page.truncated
    assert active_page.page.decision_count == 1
    assert not active_page.page.truncated
    if resumed.view is None:
        pytest.fail("Expected resumed.view to be present")
    if first.decision is None:
        pytest.fail("Expected first.decision to be present")
    assert [decision.id for decision in resumed.view.decisions] == [first.decision.id]
    assert resumed.view.decision_count == 1


async def test_changed_document_support_records_full_old_hash_and_current_activation(
    store, project, documents
):
    """A fetched version superseded before recording needs review."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("currency", "choose")
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        "harbor",
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({documents.harbor}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store, [evidence_id], scope=frozenset({documents.harbor}), max_chars=500
    )
    old_hash = fetched.outcomes[0].content_hash
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    history = DecisionTraces(store, project_id=project, agent_id="agent")

    recorded = await history.record_decision(
        "currency",
        "source",
        "use log",
        "fetched before update",
        supports=[DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )

    assert recorded.recorded
    if recorded.decision is None:
        pytest.fail("Expected recorded.decision to be present")
    support = recorded.decision.supports[0]
    assert isinstance(support, DocumentSupport)
    assert recorded.decision.review_state is ReviewState.NEEDS_REVIEW
    if recorded.decision.review_reason is None:
        pytest.fail("Expected recorded.decision.review_reason to be present")
    assert recorded.decision.review_reason.value == "source_changed_during_recording"
    assert support.content_hash == old_hash
    assert (
        support.recorded_activation_sequence
        == fetched.outcomes[0].observed_activation_sequence
        == 1
    )


async def test_refuses_inactive_decision_as_support(store, project):
    """A decision dependency must still be active when its child is recorded."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("dependency", "choose")
    event = await tasks.record_event("dependency", EventKind.NOTE, payload="source")
    if event.event is None:
        pytest.fail("Expected event.event to be present")
    support = [EventSupportInput(task_name="dependency", sequence=event.event.sequence)]
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    parent = await history.record_decision(
        "dependency", "parent", "north", "why", supports=support
    )
    if parent.decision is None:
        pytest.fail("Expected parent.decision to be present")
    await history.reject_decision(parent.decision.id, "withdrawn")

    child = await history.record_decision(
        "dependency",
        "child",
        "south",
        "why",
        supports=[*support, DecisionSupportInput(decision_id=str(parent.decision.id))],
    )

    assert not child.recorded
    assert child.error is WriteErrorCode.SUPPORT_DECISION_NOT_ACTIVE


async def test_refuses_superseded_passage_as_support(store, project, documents):
    """A decision cannot cite a fetch of a version the document has replaced."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("stale", "choose")
    start = HARBOR_TEXT.index(HARBOR_SENTENCE)
    evidence_id = span_evidence_id(
        documents.harbor, HARBOR_TEXT, start, start + len(HARBOR_SENTENCE)
    )
    await documents.graph.add(
        documents=[make_document(documents.harbor, HARBOR_TEXT_V2)]
    )
    stale = await fetch_evidence(
        store, [evidence_id], scope=frozenset({documents.harbor}), max_chars=500
    )
    assert stale.outcomes[0].status is FetchStatus.OK
    assert stale.outcomes[0].version_status is VersionStatus.EARLIER_INGEST

    history = DecisionTraces(store, project_id=project, agent_id="agent")
    result = await history.record_decision(
        "stale",
        "source",
        "keep the log",
        "the old text says so",
        supports=[DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=stale.outcomes,
    )

    assert not result.recorded
    assert result.error is WriteErrorCode.SUPPORT_NOT_CURRENT


async def test_refuses_decision_that_needs_review_as_support(store, project, documents):
    """A flagged decision cannot support another decision."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task("review", "choose")
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        "harbor",
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({documents.harbor}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store, [evidence_id], scope=frozenset({documents.harbor}), max_chars=500
    )
    await documents.graph.add(
        documents=[
            make_document(documents.harbor, "Harbor lighthouse replacement record.")
        ]
    )
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    parent = await history.record_decision(
        "review",
        "parent",
        "north",
        "why",
        supports=[DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )
    if parent.decision is None:
        pytest.fail("Expected parent.decision to be present")
    assert parent.decision.review_state is ReviewState.NEEDS_REVIEW

    child = await history.record_decision(
        "review",
        "child",
        "south",
        "why",
        supports=[DecisionSupportInput(decision_id=str(parent.decision.id))],
    )

    assert not child.recorded
    assert child.error is WriteErrorCode.SUPPORT_NEEDS_REVIEW


async def test_conflicts_page_by_next_after_choice_key(store, project):
    """Conflict pages hold 50 groups and continue after the last choice key."""
    keys = [f"choice-{index:02d}" for index in range(51)]
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    for name, conclusion in (("left", "yes"), ("right", "no")):
        await tasks.create_task(name, "choose")
        event = await tasks.record_event(name, EventKind.NOTE, payload="source")
        sequence = (event.event or pytest.fail("The note was not recorded")).sequence
        for key in keys:
            recorded = await history.record_decision(
                name,
                key,
                conclusion,
                "reason",
                supports=[EventSupportInput(task_name=name, sequence=sequence)],
            )
            assert recorded.recorded

    first = await history.list_conflicts()
    second = await history.list_conflicts(after_choice_key=first.next_after_choice_key)

    assert first.truncated
    assert [group.choice_key for group in first.groups] == keys[:50]
    assert first.next_after_choice_key == keys[49]
    assert [group.choice_key for group in second.groups] == keys[50:]
    assert not second.truncated
    assert second.next_after_choice_key is None
