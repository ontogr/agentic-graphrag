"""Chunk extraction work an MCP client performs in client mode."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from uuid import UUID

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import ChunkLlmWork, WorkResultError
from agrag.common.data_models.document import SourceName
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.extraction_reply import (
    ExtractionReply,
    ReplyClaim,
    ReplyEntity,
    ReplyRelation,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.fingerprint import fingerprint_of


def _reply_aliases(item: Mapping[str, object]) -> list[str]:
    """Return the non-empty string aliases of one reply entity."""
    aliases = item.get("aliases")
    if not isinstance(aliases, list):
        return []
    return [alias for alias in aliases if isinstance(alias, str) and alias.strip()]


def _reply_text(item: Mapping[str, object], name: str) -> str:
    """Return one reply field as text, or "" when it is absent or not text."""
    value = item.get(name)
    return value if isinstance(value, str) else ""


def _claim_text(item: Mapping[str, object], name: str) -> str | None:
    """Return one claim field as text, "" when absent, or None when not text."""
    value = item.get(name)
    if value is None:
        return ""
    return value if isinstance(value, str) else None


def _claim_refs(item: Mapping[str, object]) -> list[str]:
    """Return the about refs of one claim, with "" for each element not text.

    The blank keeps the place of an unreadable ref, so the claim is refused
    instead of losing one of its entities.
    """
    value = item.get("about")
    if not isinstance(value, list):
        return []
    return [element if isinstance(element, str) else "" for element in value]


def _claim_sentences(item: Mapping[str, object]) -> list[int]:
    """Return the sentence numbers of one claim, with 0 for each non-integer.

    No sentence has number 0, so a claim with an unreadable number is refused
    instead of losing one of its sources.
    """
    value = item.get("sentences")
    if not isinstance(value, list):
        return []
    return [
        element if isinstance(element, int) and not isinstance(element, bool) else 0
        for element in value
    ]


def _reply_mapping(value: object) -> Mapping[str, object]:
    """Return one list element as an object, or an empty one."""
    return value if isinstance(value, Mapping) else {}


def _reply_properties(item: Mapping[str, object]) -> dict[str, object]:
    """Return an item's properties, or an empty mapping when it has none."""
    value = item.get("properties")
    return dict(value) if isinstance(value, Mapping) else {}


def attach_llm_work(
    chunks: Sequence[Chunk], llm_work: Mapping[UUID, ChunkLlmWork]
) -> list[Chunk]:
    """Return copies of ``chunks`` carrying their recorded language work.

    Args:
        chunks: The chunks of one extraction batch.
        llm_work: Work keyed by chunk id. Chunks without an entry are returned
            unchanged.

    Returns:
        The chunks to pass into the write pipeline.
    """
    return [
        chunk.model_copy(update={"llm_work": llm_work[chunk.id]})
        if chunk.id is not None and chunk.id in llm_work
        else chunk
        for chunk in chunks
    ]


def extraction_content_version(
    chunk_id: UUID,
    content_hash: str,
    extraction_fingerprint: str | None,
    schema_fingerprint: str | None,
    *,
    current_schema_fingerprint: str,
    prompt_id: str,
    source_name: SourceName | None = None,
) -> str:
    """Return the hash of the inputs that determine one extraction item."""
    return fingerprint_of(
        {
            "chunk_id": str(chunk_id),
            "content_hash": content_hash,
            "extraction_fingerprint": extraction_fingerprint,
            "schema_fingerprint": schema_fingerprint,
            "current_schema_fingerprint": current_schema_fingerprint,
            "prompt_id": prompt_id,
            "source_name": (source_name.title, source_name.file_name)
            if source_name
            else None,
        }
    )


def _unknown_types(
    items: Sequence[ReplyEntity | ReplyRelation],
    kind: str,
    declared: Sequence[str],
) -> list[WorkResultError]:
    """Return one error that names the undeclared types of some items, if any."""
    unknown = dict.fromkeys(item.label for item in items if item.label not in declared)
    if not unknown:
        return []
    shown = ", ".join(json.dumps(label) for label in list(unknown)[:5])
    allowed = (
        f"Use only: {', '.join(declared)}."
        if declared
        else f"The schema declares none, so send no {kind}."
    )
    return [
        WorkResultError(
            item_id="",
            path=f"output.{kind}.label",
            message=(
                f"label is the type, not the name. These are not types: {shown}. "
                f"{allowed}"
            ),
        )
    ]


def unknown_type_errors(
    reply: ExtractionReply, schema: GraphSchema
) -> list[WorkResultError]:
    """Return the errors of a reply that uses types the schema does not declare.

    ``convert_reply`` drops such items. A client that just sent the reply can
    still correct it, so the result is refused instead.

    Args:
        reply: The parsed reply.
        schema: The types the reply must use.

    Returns:
        One error for the entities and one for the relations, when needed.
    """
    return [
        *_unknown_types(
            reply.entities, "entities", [entity.label for entity in schema.entities]
        ),
        *_unknown_types(
            reply.relations,
            "relations",
            [relation.label for relation in schema.relations],
        ),
    ]


def validate_extraction_reply(
    output: Mapping[str, object],
) -> tuple[ExtractionReply | None, list[WorkResultError]]:
    """Parse one client extraction result into the shared reply model.

    Each unreadable field falls back to "" or {}, a non-object element becomes
    an all-blank item, and unknown keys are ignored, so ``convert_reply`` and
    ``validate_extraction`` can drop and count them. An unreadable ref, sentence
    number, holder, polarity or modality of a claim stays marked as unreadable,
    so that claim is dropped whole. The result is refused when it
    cannot be read as a whole: a non-empty output with none of ``entities``,
    ``relations`` or ``claims``, or one of those keys holding a value that is
    neither a list nor null.

    Args:
        output: The result body submitted by the client.

    Returns:
        The parsed reply and no errors, or ``None`` with the error found.
    """
    if output and not any(key in output for key in ("entities", "relations", "claims")):
        return None, [
            WorkResultError(
                item_id="",
                path="output",
                message='output needs an "entities", "relations" or "claims" key.',
            )
        ]
    lists: dict[str, list[object]] = {}
    for key in ("entities", "relations", "claims"):
        value = output.get(key)
        if value is None:
            lists[key] = []
        elif isinstance(value, list):
            lists[key] = value
        else:
            return None, [
                WorkResultError(
                    item_id="",
                    path="output",
                    message=f'"{key}" must be a list or null.',
                )
            ]
    return (
        ExtractionReply(
            entities=[
                ReplyEntity(
                    label=_reply_text(item, "label"),
                    text=_reply_text(item, "text"),
                    description=_reply_text(item, "description"),
                    properties=_reply_properties(item),
                    ref=_reply_text(item, "ref"),
                    aliases=_reply_aliases(item),
                    is_source_document=item.get("is_source_document") is True,
                )
                for item in map(_reply_mapping, lists["entities"])
            ],
            relations=[
                ReplyRelation(
                    label=_reply_text(item, "label"),
                    source_text=_reply_text(item, "source_text"),
                    target_text=_reply_text(item, "target_text"),
                    source_ref=_reply_text(item, "source_ref"),
                    target_ref=_reply_text(item, "target_ref"),
                    quote=_reply_text(item, "quote"),
                )
                for item in map(_reply_mapping, lists["relations"])
            ],
            claims=[
                ReplyClaim(
                    text=_reply_text(item, "text"),
                    sentences=_claim_sentences(item),
                    about=_claim_refs(item),
                    holder=_claim_text(item, "holder"),
                    polarity=_claim_text(item, "polarity"),
                    modality=_claim_text(item, "modality"),
                )
                for item in map(_reply_mapping, lists["claims"])
            ],
        ),
        [],
    )


def stored_local_result(local_result: str | None) -> ExtractionResult | None:
    """Parse the local extraction result stored on a pending chunk."""
    if not local_result:
        return None
    return ExtractionResult.model_validate(json.loads(local_result))
