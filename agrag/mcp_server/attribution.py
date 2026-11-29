"""Per-task attribution for the passages a serving layer actually delivered."""

from collections.abc import Sequence

from agrag.common.data_models.entity_search import EntityResult, ExplorationResult
from agrag.common.data_models.evidence import EvidenceSearchResult, FetchResult
from agrag.common.data_models.navigation import NavigationResult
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
    await history.record_read_keys(task_name, document_keys)
