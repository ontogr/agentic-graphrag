"""Reads the document runs that replies and document listings report."""

from collections.abc import Iterable, Sequence

from agrag.common.data_models.document import DocumentSummary
from agrag.common.data_models.document_run import (
    MAX_UNIT_ATTEMPTS,
    DocumentRunState,
    DocumentRunStatus,
    build_run_status,
)
from agrag.cypher.document_runs import runs_progress_query
from agrag.graphdb.base import GraphStore


async def run_statuses(
    graph_store: GraphStore, document_keys: Iterable[str]
) -> dict[str, DocumentRunStatus]:
    """Return the status of each key's run, keyed by document key.

    A complete run is included, so its chunk counts stay readable. A key that
    has no run is absent from the result.

    Args:
        graph_store: The store that holds the runs.
        document_keys: The keys to look up. Duplicates are ignored.

    Returns:
        The status of each run among the keys.
    """
    keys = sorted(set(document_keys))
    if not keys:
        return {}
    rows = await graph_store.execute_read(
        runs_progress_query(),
        {"document_keys": keys, "max_attempts": MAX_UNIT_ATTEMPTS},
    )
    return {
        str(row["document_key"]): build_run_status(
            document_key=str(row["document_key"]),
            state=DocumentRunState(str(row["state"])),
            cause=str(row["cause"]) if row.get("cause") is not None else None,
            waiting=str(row["waiting"]) if row.get("waiting") is not None else None,
            units=int(row["units"]),
            done=int(row["done"]),
            failed=int(row["failed"]),
        )
        for row in rows
    }


async def attach_run_statuses(
    graph_store: GraphStore, summaries: Sequence[DocumentSummary]
) -> list[DocumentSummary]:
    """Return the summaries with the run of each document attached.

    Args:
        graph_store: The store that holds the runs.
        summaries: The document summaries to complete.

    Returns:
        One summary per input, in the same order, with ``run`` set when the
        document has a run and None otherwise.
    """
    runs = await run_statuses(
        graph_store, [summary.document_key for summary in summaries]
    )
    return [
        summary.model_copy(update={"run": runs.get(summary.document_key)})
        for summary in summaries
    ]
