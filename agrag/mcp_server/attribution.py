"""What the serving layer delivered, recorded for task scope checks."""

from collections.abc import Sequence

from agrag.common.data_models.decision import (
    ConflictList,
    DecisionHit,
    DecisionLookup,
    DecisionPageLookup,
    DecisionReviewList,
    DecisionSearchResult,
)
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
    if not isinstance(result, ThemeResult):
        return []
    return sorted(
        {passage.document_key for theme in result.themes for passage in theme.passages}
    )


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
    history: ConversationHistory,
    task_name: str | None,
    decision_ids: Sequence[str],
) -> None:
    """Persist delivered decision ids on the task that a read names.

    Args:
        history: The history service of the session.
        task_name: The task the read names, or None when it names none.
        decision_ids: Ids of the decisions whose content was delivered.
    """
    if not task_name or not decision_ids:
        return
    await history.record_decision_reads(task_name, decision_ids)
