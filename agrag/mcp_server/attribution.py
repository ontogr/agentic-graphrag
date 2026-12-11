"""Per-task attribution for the passages a serving layer actually delivered."""

from collections.abc import Sequence

from agrag.common.data_models.decision import (
    ConflictList,
    DecisionHit,
    DecisionLookup,
    DecisionPageLookup,
    DecisionReviewList,
    DecisionSearchResult,
)
from agrag.common.data_models.entity_search import EntityResult, ExplorationResult
from agrag.common.data_models.evidence import EvidenceSearchResult, FetchResult
from agrag.common.data_models.navigation import NavigationResult
from agrag.common.data_models.task import TaskLookup
from agrag.common.data_models.theme_search import ThemeResult
from agrag.history import ConversationHistory


def delivered_document_keys(result: object) -> list[str]:
    """Return the document keys of text present in a delivered result.

    Call this after the serving layer applies its response limit, so a passage
    cut from the response is not attributed to the task. Results without passage
    text contribute no keys.

    Args:
        result: One evidence result model.

    Returns:
        Distinct document keys in a stable order.
    """
    keys: set[str] = set()
    if isinstance(result, EvidenceSearchResult):
        keys.update(hit.document_key for hit in result.hits)
    elif isinstance(result, FetchResult):
        keys.update(key for outcome in result.outcomes if (key := outcome.document_key))
    elif isinstance(result, NavigationResult):
        keys.update(item.document_key for item in result.items)
    elif isinstance(result, EntityResult):
        keys.update(
            passage.document_key for hit in result.hits for passage in hit.support
        )
        keys.update(
            passage.document_key
            for hit in result.hits
            for edge in hit.derived_relationships
            for passage in edge.evidence
        )
    elif isinstance(result, ExplorationResult):
        keys.update(
            passage.document_key for edge in result.edges for passage in edge.evidence
        )
    elif isinstance(result, ThemeResult):
        keys.update(
            passage.document_key
            for theme in result.themes
            for passage in theme.passages
        )
    return sorted(keys)


async def attribute_read(
    history: ConversationHistory | None,
    task_name: str | None,
    document_keys: Sequence[str],
) -> None:
    """Persist delivered document keys on an explicitly named task.

    An untagged read stays standalone and adds no history provenance. The
    entry point is shared so decision-read attribution can use the same path.

    Args:
        history: The history service that owns the task, or None when the
            serving layer has no writable history.
        task_name: The task the read contributed to, or None for a standalone
            read.
        document_keys: Keys of the documents whose text was delivered.
    """
    if history is None or not task_name or not document_keys:
        return
    await history.record_document_reads(task_name, document_keys)


def delivered_decision_ids(result: object) -> list[str]:
    """Return ids of decisions present in a delivered result.

    Call this after the response limit has been applied, so a decision cut
    from the response is not attributed. Results without decision content
    contribute no ids.

    Args:
        result: One decision or task read model.

    Returns:
        Distinct decision ids in a stable order.
    """
    ids: set[str] = set()
    if isinstance(result, list):
        for item in result:
            ids.update(delivered_decision_ids(item))
    elif isinstance(result, (DecisionHit, DecisionLookup)):
        if result.decision is not None:
            ids.add(str(result.decision.id))
    elif isinstance(result, DecisionSearchResult):
        ids.update(delivered_decision_ids(result.hits))
    elif isinstance(result, DecisionPageLookup):
        ids.update(str(decision.id) for decision in result.page.decisions)
    elif isinstance(result, DecisionReviewList):
        ids.update(str(decision.id) for decision in result.decisions)
    elif isinstance(result, ConflictList):
        ids.update(
            str(decision.id) for group in result.groups for decision in group.decisions
        )
    elif isinstance(result, TaskLookup) and result.view is not None:
        ids.update(result.view.decision_ids())
    return sorted(ids)


async def attribute_decision_read(
    history: ConversationHistory | None,
    task_name: str | None,
    decision_ids: Sequence[str],
) -> None:
    """Persist delivered decision ids on an explicitly named task.

    An untagged read stays standalone and adds no task provenance.

    Args:
        history: The history service that owns the task, or None when the
            serving layer has no writable history.
        task_name: The task the read contributed to, or None for a standalone
            read.
        decision_ids: Ids of the decisions whose content was delivered.
    """
    if history is None or not task_name or not decision_ids:
        return
    await history.record_decision_reads(task_name, decision_ids)
