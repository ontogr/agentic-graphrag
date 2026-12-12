"""Exercise the staleness of decision supports on reads through the history store."""

from uuid import UUID

import pytest

from agrag.common.data_models.decision import (
    DocumentSupport,
    DocumentSupportInput,
    DocumentSupportStaleness,
    ReviewState,
    SupportStaleness,
)
from agrag.common.data_models.evidence import EvidenceSearchMode, FetchStatus
from agrag.common.data_models.task import EventKind
from agrag.common.data_models.update_decision import UpdateDecision
from agrag.decisions import DecisionTraces, decision_revision
from agrag.evidence import fetch_evidence, search_evidence
from agrag.history.tasks import ConversationHistory
from tests.integration.retrieval.evidence._corpus import (
    HEADED_BODY,
    HEADED_HEADING,
    BagOfWordsEmbedder,
    make_document,
    make_headed_document,
    make_sectioned_document,
)


SCHEDULE_HEADING = "Lighthouse Schedule"
SCHEDULE_TEXT = (
    "The keeper climbs the tower at dusk and checks the lamp, the oil reservoir "
    "and the glass panes before the first watch begins."
)
PIER_HEADING = "Pier Inspections"
PIER_TEXT = (
    "Inspectors walk the pier every spring and record each cracked piling, "
    "each loose plank and each rusted cleat in the harbor ledger."
)
PIER_TEXT_REVISED = (
    "Inspectors walk the pier every autumn and record each cracked piling, "
    "each loose plank and each rusted cleat in the harbor ledger."
)
PIER_CHUNK_TEXT = f"{PIER_HEADING}\n\n{PIER_TEXT}"
PIER_CHUNK_TEXT_REVISED = f"{PIER_HEADING}\n\n{PIER_TEXT_REVISED}"


def _sectioned(key: str, pier_text: str):
    """Build a document with a lighthouse section and a pier section."""
    return make_sectioned_document(
        key,
        [(SCHEDULE_HEADING, [SCHEDULE_TEXT]), (PIER_HEADING, [pier_text])],
    )


def _policy_markdown(*, status: str) -> str:
    """Return a policy file whose only changing header value is its status."""
    return (
        f"---\ntitle: Harbor policy\nstatus: {status}\n---\n\n"
        "Harbor pier inspections happen every spring.\n"
    )


async def _record_citation(
    store, project: str, key: str, query: str, task_name: str
) -> tuple[DecisionTraces, UUID]:
    """Cite the best lexical hit for a query in one document and record a decision."""
    tasks = ConversationHistory(store, project_id=project, agent_id="agent")
    await tasks.create_task(task_name, "decide from a document")
    await tasks.record_event(task_name, EventKind.NOTE, payload="staleness fixture")
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        query,
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({key}),
        limit=5,
    )
    evidence_id = found.hits[0].evidence_id
    fetched = await fetch_evidence(
        store, [evidence_id], scope=frozenset({key}), max_chars=500
    )
    assert fetched.outcomes[0].status is FetchStatus.OK
    history = DecisionTraces(store, project_id=project, agent_id="agent")
    result = await history.record_decision(
        task_name,
        f"choice-{task_name}",
        "use the cited passage",
        "document support",
        supports=[DocumentSupportInput(evidence_id=evidence_id)],
        fetched_evidence=fetched.outcomes,
    )
    assert result.recorded
    if result.decision is None:
        pytest.fail("Expected result.decision to be present")
    return history, result.decision.id


async def _staleness(
    history: DecisionTraces, decision_id: UUID
) -> DocumentSupportStaleness:
    """Read a decision and return the staleness of its one document support."""
    lookup = await history.get_decision(decision_id)
    if lookup.decision is None:
        pytest.fail("Expected the decision to be readable")
    (support,) = lookup.decision.supports
    if not isinstance(support, DocumentSupport) or support.staleness is None:
        pytest.fail("Expected staleness for the document support")
    return support.staleness


async def test_edit_outside_cited_passage_reports_document_changed(
    store, project, documents
):
    """An edit to another section leaves the cited passage unchanged."""
    key = documents.key("sectioned-outside")
    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT)])
    history, decision_id = await _record_citation(
        store, project, key, "lamp", "outside-edit"
    )
    assert (await _staleness(history, decision_id)).status is SupportStaleness.CURRENT

    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT_REVISED)])

    staleness = await _staleness(history, decision_id)
    assert staleness.status is SupportStaleness.DOCUMENT_CHANGED_PASSAGE_UNCHANGED
    assert staleness.label == "document changed, cited passage unchanged"
    assert staleness.old_text is None
    assert staleness.new_text is None


async def test_edit_inside_cited_passage_reports_old_and_new_text(
    store, project, documents
):
    """An edit inside the cited section returns the old and the revised passage."""
    key = documents.key("sectioned-inside")
    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT)])
    history, decision_id = await _record_citation(
        store, project, key, "pier", "inside-edit"
    )

    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT_REVISED)])

    staleness = await _staleness(history, decision_id)
    assert staleness.status is SupportStaleness.PASSAGE_CHANGED
    assert staleness.label == "cited passage changed"
    assert staleness.old_text == PIER_CHUNK_TEXT
    assert staleness.new_text == PIER_CHUNK_TEXT_REVISED

    flagged = await history.list_decisions_for_review(limit=5)
    listed = [item for item in flagged.decisions if item.id == decision_id]
    assert listed[0].review_state is ReviewState.NEEDS_REVIEW
    (support,) = listed[0].supports
    if not isinstance(support, DocumentSupport):
        pytest.fail("Expected a document support in the review list")
    assert support.staleness == staleness
    search_hits = await history.search_decisions(
        '"cited passage"', task_name="inside-edit"
    )
    lookup = await history.list_decisions("inside-edit")
    assert lookup.page is not None
    (hit,) = search_hits
    (decision,) = lookup.page.decisions
    assert hit.decision.id == decision.id == decision_id
    assert hit.decision.supports == decision.supports == listed[0].supports


async def test_changed_passage_reports_when_current_section_is_missing(
    store, project, documents
):
    """A missing section leaves the new passage empty and includes a label."""
    key = documents.key("sectioned-missing-heading")
    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT)])
    history, decision_id = await _record_citation(
        store, project, key, "pier", "missing-heading"
    )

    changed_document = make_sectioned_document(
        key,
        [(SCHEDULE_HEADING, [SCHEDULE_TEXT]), ("Autumn work", [PIER_TEXT_REVISED])],
    )
    await documents.graph.add(documents=[changed_document])

    staleness = await _staleness(history, decision_id)
    assert staleness.status is SupportStaleness.PASSAGE_CHANGED
    assert staleness.old_text == PIER_CHUNK_TEXT
    assert staleness.new_text is None
    assert staleness.label == (
        "cited passage changed; section not found in the current document"
    )


@pytest.mark.parametrize("removal", ["delete_document", "purge_document"])
async def test_removed_document_reports_source_removed_without_text(
    store, project, documents, removal
):
    """A deleted or purged source reports source_removed and returns no text."""
    key = documents.key("sectioned-removed")
    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT)])
    history, decision_id = await _record_citation(
        store, project, key, "pier", f"removed-{removal}"
    )

    await getattr(documents.graph, removal)(key)

    staleness = await _staleness(history, decision_id)
    assert staleness.status is SupportStaleness.SOURCE_REMOVED
    assert staleness.label is None
    assert staleness.old_text is None
    assert staleness.new_text is None
    lookup = await history.get_decision(decision_id)
    assert PIER_TEXT not in lookup.model_dump_json()


async def test_header_only_change_reports_document_changed(
    store, project, documents, tmp_path
):
    """A front matter change alone reports document_changed with the passage intact."""
    key = documents.key("policy-header")
    source = tmp_path / "policy.md"
    await documents.graph.add(
        documents=[make_document(key, "Placeholder harbor seed text.")]
    )
    source.write_text(_policy_markdown(status="draft"))
    await documents.graph.update(key, sources=source)
    history, decision_id = await _record_citation(
        store, project, key, "pier", "header-only"
    )

    source.write_text(_policy_markdown(status="final"))
    result = await documents.graph.update(key, sources=source)

    assert result.decision is UpdateDecision.METADATA_ONLY
    staleness = await _staleness(history, decision_id)
    assert staleness.status is SupportStaleness.DOCUMENT_CHANGED_PASSAGE_UNCHANGED
    assert staleness.old_text is None
    assert staleness.new_text is None


async def test_rejection_accepts_the_preview_revision_of_a_current_support(
    store, project, documents
):
    """A rejection accepts the revision read with current support staleness."""
    key = documents.key("reject-current-support")
    await documents.graph.add(documents=[_sectioned(key, PIER_TEXT)])
    history, decision_id = await _record_citation(
        store, project, key, "pier", "reject-current-support"
    )
    preview = await history.get_decision(decision_id)
    if preview.decision is None:
        pytest.fail("Expected the decision to be readable")
    (support,) = preview.decision.supports
    if not isinstance(support, DocumentSupport) or support.staleness is None:
        pytest.fail("Expected staleness for the document support")
    assert support.staleness.status is SupportStaleness.CURRENT

    result = await history.reject_decision(
        decision_id,
        "no longer accepted",
        expected_revision=decision_revision(preview),
    )

    assert result.recorded
    assert result.error is None


async def test_chunk_citation_with_inline_heading_reports_the_fetched_text(
    store, project, documents
):
    """A headed chunk citation reports the text that fetch returned."""
    key = documents.key("headed-citation")
    await documents.graph.add(documents=[make_headed_document(key)])
    history, decision_id = await _record_citation(
        store, project, key, "lighthouse keeper fog", "headed-citation"
    )
    lookup = await history.get_decision(decision_id)
    if lookup.decision is None:
        pytest.fail("Expected the decision to be readable")
    (support,) = lookup.decision.supports
    if not isinstance(support, DocumentSupport):
        pytest.fail("Expected a document support")
    fetched = await fetch_evidence(
        store, [support.evidence_id], scope=frozenset({key}), max_chars=8000
    )
    quote = fetched.outcomes[0].text
    if quote is None:
        pytest.fail("Expected the cited chunk to be readable")
    assert quote.startswith(HEADED_HEADING)

    revised_body = "The lighthouse keeper logged a fog warning at first light."
    await documents.graph.add(
        documents=[make_sectioned_document(key, [(HEADED_HEADING, [revised_body])])]
    )

    staleness = await _staleness(history, decision_id)

    assert staleness.status is SupportStaleness.PASSAGE_CHANGED
    assert staleness.old_text == quote
    assert staleness.new_text is not None
    assert staleness.new_text.startswith(HEADED_HEADING)


async def test_chunk_citation_with_inline_heading_flags_a_heading_edit(
    store, project, documents
):
    """A heading edit alone changes the text of a cited chunk."""
    key = documents.key("headed-heading-edit")
    await documents.graph.add(documents=[make_headed_document(key)])
    history, decision_id = await _record_citation(
        store, project, key, "lighthouse keeper fog", "headed-heading-edit"
    )

    revised_heading = "Harbor Notices"
    await documents.graph.add(
        documents=[make_sectioned_document(key, [(revised_heading, HEADED_BODY)])]
    )

    staleness = await _staleness(history, decision_id)

    assert staleness.status is SupportStaleness.PASSAGE_CHANGED
    assert staleness.old_text is not None
    assert staleness.old_text.startswith(HEADED_HEADING)
