"""Models for LLM work an MCP client performs on the graph's behalf.

The graph runs only the local models in client mode. It records the work a
server-side LLM would have done as pending items, and a client returns results
through the MCP tools. The models here carry the instructions, schemas, inputs,
results and validation errors of that exchange.
"""

from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from agrag.common.data_models.dropped import ExtractionReport
from agrag.common.data_models.stage_failure import StageFailure


class PendingWorkKind(StrEnum):
    """The kinds of work a client model can perform."""

    EXTRACTION = "extraction"
    MATCH_VERIFICATION = "match_verification"
    COMMUNITY_REPORT = "community_report"


class ChunkLlmWork(BaseModel):
    """The language work recorded on one chunk.

    The local result is stored while the item is pending. The validated reply
    and its origin are stored once the item is applied. Both results are JSON
    text so the graph stores them as plain properties.

    Attributes:
        chunk_id: The chunk this work belongs to. It is not stored on the
            chunk node; the commit uses it to find the row to update.
        state: ``pending`` while awaiting a client result, ``applied`` after
            one has been accepted.
        rank_group: Ordering group from the escalation plan of the pending run.
        rank_score: Weakest span score from that plan, or ``None`` when the
            chunk had no scored span.
        local_result: The local extraction result as JSON, stored while pending.
        client_result: The validated client result as JSON, stored when applied.
        client_model: Model name reported by the client that applied the result.
        client_prompt: Prompt identity of the client work item.
    """

    chunk_id: UUID | None = None
    state: Literal["pending", "applied"] = "pending"
    rank_group: int | None = None
    rank_score: float | None = None
    local_result: str | None = None
    client_result: str | None = None
    client_model: str | None = None
    client_prompt: str | None = None


class PendingWorkItem(BaseModel):
    """One pending item and the input a client needs to complete it.

    Attributes:
        item_id: Opaque work item key the client echoes in its result. It is
            not a chunk or candidate id.
        content_version: Hash of the inputs the item was built from. A result
            is stale when the graph no longer reports this version.
        input: The untrusted source text and context for the item.
    """

    item_id: str
    content_version: str
    input: dict[str, object]


class PendingWorkBatch(BaseModel):
    """One page of pending work of a single kind.

    Attributes:
        kind: The kind of work in the batch.
        remaining: How many items of this kind are still pending after the page.
        instructions: Directions for the client model, including the warning
            that source text is untrusted data.
        output_schema: JSON schema the result of every item must match. Empty
            for extraction, where the instructions carry the output format.
        schema_types: The graph types relevant to this batch, with their
            descriptions. Empty for extraction, where the instructions list
            the types.
        items: The pending items, weakest or oldest first.
    """

    kind: PendingWorkKind
    remaining: int
    instructions: str
    output_schema: dict[str, object] = Field(default_factory=dict)
    schema_types: list[dict[str, object]] = Field(default_factory=list)
    items: list[PendingWorkItem] = Field(default_factory=list)


RESULT_ENVELOPE_INSTRUCTION = (
    "Submit one result per item as {item_id, content_version, output}. Copy "
    "item_id and content_version from the item, and put the answer in output."
)


class WorkResult(BaseModel):
    """A client's result for one pending item.

    Attributes:
        item_id: The id from the pending batch.
        content_version: The version from the pending batch.
        output: The result body, validated before any write starts.
    """

    item_id: str
    content_version: str
    output: dict[str, object]


class WorkResultError(BaseModel):
    """A correctable validation error for one submitted result.

    Attributes:
        item_id: The item whose result was refused.
        path: JSON path of the offending field, or the item root.
        message: What the client must change.
    """

    item_id: str
    path: str
    message: str


class PostCommitFailure(BaseModel):
    """A failure after a result was saved.

    The result stays saved. Its follow-up work, such as match questions or the
    external vector copy of a community report, may be missing.

    Attributes:
        item_id: The submitted item whose result the failed step belongs to, or
            ``None`` when the failed step follows the whole submission.
        failure: The failure the post-commit cleanup recorded.
    """

    item_id: str | None
    failure: StageFailure


class SubmitOutcome(BaseModel):
    """The outcome of one submission.

    Check ``accepted``, ``errors`` and ``post_commit_failures``, then resubmit
    refused items. These fields can all be non-empty: invalid results are
    reported beside the ones that were applied.

    Attributes:
        job_id: The write job that applies accepted results, or ``None`` when
            nothing was accepted or the graph applied the work directly.
        accepted: How many results passed validation and changed the graph.
        errors: One entry per refused result.
        post_commit_failures: One entry per failure after a result was saved.
            The saved result is not undone. For a community report, sending the
            same report again repeats a failed vector copy.
        report: The counts of extracted items the applied results saved and
            removed, final because the write finished inside the job. ``None``
            for match and community work.
    """

    job_id: str | None = None
    accepted: int = 0
    errors: list[WorkResultError] = Field(default_factory=list)
    post_commit_failures: list[PostCommitFailure] = Field(default_factory=list)
    report: ExtractionReport | None = None
