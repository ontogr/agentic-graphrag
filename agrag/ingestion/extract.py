"""The Extractor interface: reads one Chunk and produces an ExtractionResult."""

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast, get_args
from uuid import UUID

from dotenv import load_dotenv
from opentelemetry.trace import Tracer
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import SourceName
from agrag.common.data_models.dropped import DroppedCount, DroppedKind, DroppedReason
from agrag.common.data_models.extraction import (
    ClaimModality,
    ExtractedClaim,
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.extraction_reply import (
    ExtractionReply,
    ReplyClaim,
    ReplyEntity,
    ReplyRelation,
)
from agrag.common.data_models.graph_schema import (
    GraphSchema,
    PropertySpec,
)
from agrag.common.text import normalize_text, numbered_sentences, sentence_spans
from agrag.ingestion._gliner_decode import decode_gliner
from agrag.ingestion._mentions import (
    endpoint_key,
    locate_mentions,
    mention_key,
    occurrences,
    quoted_text,
)
from agrag.ingestion.client_work.extraction import validate_extraction_reply
from agrag.ingestion.settings import ExtractionSettings
from agrag.llm.client_config import LLMClientConfig, RetryConfig
from agrag.llm.retry import NO_RETRY, call_with_retry
from agrag.llm.tracing import new_collector
from agrag.loaders.errors import IngestionError
from agrag.observability import get_tracer


logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agrag.llm.baml_client.runtime import BamlCallOptions
    from agrag.llm.baml_client.type_builder import TypeBuilder


class _CandidateSpec(TypedDict):
    """One entity an earlier extractor kept, as the prompt lists it."""

    label: str
    text: str


def _candidate_specs(
    candidates: Sequence[ExtractedEntity] | None,
) -> list[_CandidateSpec] | None:
    """Return the candidate entries for the prompt, or None when there are none."""
    if not candidates:
        return None
    return [{"label": entity.label, "text": entity.text} for entity in candidates]


def _prompt_type_lists(schema: GraphSchema) -> tuple[str, str]:
    """Return the entity and relation type text for the extraction prompt.

    Each relation names every allowed pair, grouped by source type so a
    relation with many targets stays compact. The relation text is empty when
    the schema declares no relation types.

    Args:
        schema: The schema whose types the prompt offers.

    Returns:
        The entity lines and the relation lines, each joined by newlines.
    """
    entity_lines = [
        f"- {entity_type.label}: {entity_type.description}"
        for entity_type in schema.entities
    ]
    relation_lines: list[str] = []
    for relation_type in schema.relations:
        targets_by_source: dict[str, list[str]] = {}
        for source, target in relation_type.patterns:
            targets_by_source.setdefault(source, []).append(target)
        pairs = "; ".join(
            f"{source} -> {', '.join(targets)}"
            for source, targets in targets_by_source.items()
        )
        line = f"- {relation_type.label}: {relation_type.description}"
        relation_lines.append(f"{line} Allowed pairs: {pairs or '(none)'}.")
    return "\n".join(entity_lines), "\n".join(relation_lines)


def _describe_property(name: str, spec: PropertySpec) -> str:
    """Return one declared property with its type, requiredness and guidance."""
    details = [spec.type]
    if spec.required:
        details.append("required")
    if spec.enum:
        details.append(f"one of {', '.join(spec.enum)}")
    text = f"{name} ({'; '.join(details)})"
    return f"{text}: {spec.description}" if spec.description else text


def _describe_properties(schema: GraphSchema) -> str | None:
    """Return the guidance for the entity ``properties`` field, or None.

    The field exists only when at least one entity type declares properties.
    A BAML class field is static, while declared properties vary by label, so
    the declared names travel in this description, one line per type.

    Args:
        schema: The schema whose entity types declare properties.

    Returns:
        The field description, or ``None`` when no entity type declares a
        property and the model should not be asked for any.
    """
    lines: list[str] = []
    for entity_type in schema.entities:
        if not entity_type.properties:
            continue
        declared = ", ".join(
            _describe_property(name, spec)
            for name, spec in entity_type.properties.items()
        )
        lines.append(f"{entity_type.label}: {declared}")
    if not lines:
        return None
    return (
        "Property values this entity's type declares, keyed by property name, "
        "taken only from what the text states. Leave out any property the text "
        "does not state. Do not invent property names or values. Declared "
        "properties by type: " + "; ".join(lines)
    )


def _type_builder_for(schema: GraphSchema) -> "TypeBuilder":
    """Return a TypeBuilder that adds the schema's declared properties.

    Labels are plain strings, so the only dynamic field is the entity
    ``properties`` map. It is added when an entity type declares
    properties, with one description line per type.
    """
    from agrag.llm.baml_client.type_builder import TypeBuilder  # noqa: PLC0415

    builder = TypeBuilder()
    properties = _describe_properties(schema)
    if properties is not None:
        builder.BAMLExtractedEntity.add_property(
            "properties", builder.map(builder.string(), builder.string()).optional()
        ).description(properties)
    return builder


def _message_text(content: object) -> str:
    """Return the text of one rendered message content.

    BAML renders content as one string, or as a list of text blocks when the
    provider splits it.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text", "")) for block in content if isinstance(block, dict)
        )
    return ""


async def render_extraction_prompt(
    chunk_text: str,
    section: str | None,
    candidates: Sequence[ExtractedEntity] | None,
    schema: GraphSchema,
    *,
    source_name: SourceName | None = None,
) -> tuple[str, str]:
    """Render the extraction prompt without calling a model.

    Client work hands this prompt to the client's model, so the BAML extractor
    and the client model read the same instructions, types and passage. The
    passage is shown as numbered sentences, which claims cite by number.

    Args:
        chunk_text: The passage to extract from.
        section: The heading path as one line, or None to leave it out.
        candidates: Entities an earlier extractor kept, or None.
        schema: The entity and relation types the prompt offers.
        source_name: The title and file name for references to the document itself.

    Returns:
        The system message and the user message, as text.
    """
    from agrag.llm.baml_client import b  # noqa: PLC0415

    entity_types, relation_types = _prompt_type_lists(schema)
    request = await b.request.ExtractEntitiesAndRelations(
        numbered_sentences(chunk_text),
        section,
        _candidate_specs(candidates),
        entity_types,
        relation_types,
        source_name.prompt_text() if source_name else None,
        {"tb": _type_builder_for(schema)},
    )
    messages = request.body.json()["messages"]
    return _message_text(messages[0]["content"]), _message_text(messages[1]["content"])


def _raw_properties(entity: object) -> dict[str, object]:
    """Return the ``properties`` the model attached to one raw entity.

    The field is added to the BAML class at call time, so the generated type
    holds it as an extra field (``model_extra``). It is absent when the schema
    declares no properties or the model left it out.
    """
    extra = getattr(entity, "model_extra", None) or {}
    value = extra.get("properties")
    return dict(value) if isinstance(value, dict) else {}


def _log_missing_required_properties(
    chunk_id: UUID, entities: Sequence[ExtractedEntity], schema: GraphSchema
) -> None:
    """Log one warning for each entity that omits a required property.

    The entities are kept; the warning only reports the gap. Only properties
    declared on the entity's own label count. The message holds the label,
    the chunk id and the property names, never the chunk text.

    Args:
        chunk_id: The id of the chunk the entities were found in.
        entities: The entities located in the chunk.
        schema: The schema whose entity types declare the properties.
    """
    required_by_label = {
        entity_type.label: [
            name for name, spec in entity_type.properties.items() if spec.required
        ]
        for entity_type in schema.entities
    }
    for entity in entities:
        missing = [
            name
            for name in required_by_label.get(entity.label, [])
            if name not in entity.properties
        ]
        if missing:
            logger.warning(
                "Entity of label %s in chunk %s is missing required properties: %s",
                entity.label,
                chunk_id,
                ", ".join(missing),
            )


def _resolve_end(
    text: str,
    ref: str,
    text_index: dict[str, list[int]],
    ref_index: dict[str, list[int]],
    located: list[tuple[ReplyEntity, int | None, int | None, int]],
) -> tuple[list[int], DroppedReason | None]:
    """Return the kept entities one relation end may name, in preference order.

    A ref is authoritative: a ref that names no entity, names two, or names
    one whose text differs from the end's text is ``bad_ref`` and never falls
    back to the text. Without a ref the text decides, with an exact spelling
    first; a text that fits two entities that both carry refs is
    ``ambiguous_endpoint``.
    """
    if ref:
        candidates = ref_index.get(ref, [])
        if len(candidates) != 1 or endpoint_key(located[candidates[0]][0].text) != (
            endpoint_key(text)
        ):
            return [], "bad_ref"
        return candidates, None
    candidates = text_index.get(endpoint_key(text), [])
    if sum(1 for index in candidates if located[index][0].ref) >= 2:
        return [], "ambiguous_endpoint"
    return sorted(candidates, key=lambda index: located[index][0].text != text), None


def _first_pair_matching(
    source_candidates: list[int],
    target_candidates: list[int],
    located: list[tuple[ReplyEntity, int | None, int | None, int]],
    accept: Callable[[str, str], bool],
) -> tuple[int, int] | None:
    """Return the first non-self pair whose labels pass ``accept``.

    Two mentions of one name still form a relation when no ref tells them
    apart, so the same index is skipped rather than ending the search.
    """
    for source_index in source_candidates:
        for target_index in target_candidates:
            if source_index == target_index:
                continue
            if accept(located[source_index][0].label, located[target_index][0].label):
                return (source_index, target_index)
    return None


def _resolve_claim_ref(
    ref: str, ref_index: dict[str, list[int]], reply_entities: Sequence[ReplyEntity]
) -> tuple[int | None, DroppedReason | None]:
    """Return the one kept entity a claim ref names, or the reason it names none.

    A ref that names a dropped entity is ``dropped_entity``. Any other ref
    that does not name exactly one kept entity, including a blank one, is
    ``bad_ref``. Names and aliases are never used.
    """
    if not ref.strip():
        return None, "bad_ref"
    candidates = ref_index.get(ref, [])
    if len(candidates) == 1:
        return candidates[0], None
    if len(candidates) >= 2:
        return None, "bad_ref"
    if any(entity.ref == ref for entity in reply_entities):
        return None, "dropped_entity"
    return None, "bad_ref"


def validate_extraction(
    result: ExtractionResult, schema: GraphSchema
) -> ExtractionResult:
    """Drop entities and relations that the schema does not declare.

    The pipeline applies this to the result of every extractor, so a custom
    extractor cannot send an undeclared label to the graph. An entity
    survives only when its label is a declared EntityType, and keeps the
    built-in ``description`` plus only the property keys that EntityType
    declares. A relation survives only when both
    of its entities survive and ``schema.allows`` accepts its label and
    resolved (source label, target label) pair. A claim survives only when
    every entity it is about and its holder survive; a claim that names a
    removed entity is dropped whole and counted. Undeclared property keys are
    removed and counted. Relation and claim indices are remapped to the
    surviving entities. A drop is logged with a count.

    Args:
        result: The extractor's result, before schema validation.
        schema: The schema entities and relations are validated against.

    Returns:
        A copy of ``result`` holding only schema-declared entities, relations
        and claims, with their indices remapped, each entity's properties
        limited to ``description`` and its declared keys, and a count for
        every removed item. ``needs_properties`` is preserved.
    """
    entity_types_by_label = {
        entity_type.label: entity_type for entity_type in schema.entities
    }
    valid_entities: list[ExtractedEntity] = []
    dropped: list[DroppedCount] = list(result.dropped)
    index_remap: dict[int, int] = {}
    dropped_properties = 0
    for old_index, entity in enumerate(result.entities):
        entity_type = entity_types_by_label.get(entity.label)
        if entity_type is None:
            continue
        index_remap[old_index] = len(valid_entities)
        valid_entity = entity
        if entity.properties:
            declared = {
                key: value
                for key, value in entity.properties.items()
                if key == "description" or key in entity_type.properties
            }
            if declared != entity.properties:
                undeclared = [
                    key
                    for key in entity.properties
                    if key != "description" and key not in entity_type.properties
                ]
                dropped_properties += len(undeclared)
                dropped.extend(
                    DroppedCount(
                        kind="property",
                        label=key,
                        reason="property",
                        count=1,
                        chunk_id=entity.chunk_id,
                    )
                    for key in undeclared
                )
                valid_entity = entity.model_copy(update={"properties": declared})
        valid_entities.append(valid_entity)

    valid_relations: list[ExtractedRelation] = []
    for relation in result.relations:
        if (
            relation.source_index not in index_remap
            or relation.target_index not in index_remap
        ):
            continue
        new_source = index_remap[relation.source_index]
        new_target = index_remap[relation.target_index]
        if not schema.allows(
            relation.label,
            valid_entities[new_source].label,
            valid_entities[new_target].label,
        ):
            continue
        valid_relations.append(
            relation.model_copy(
                update={"source_index": new_source, "target_index": new_target}
            )
        )

    valid_claims: list[ExtractedClaim] = []
    for claim in result.claims:
        referenced = [
            *claim.about_indexes,
            *([] if claim.holder_index is None else [claim.holder_index]),
        ]
        if any(index not in index_remap for index in referenced):
            dropped.append(
                DroppedCount(
                    kind="claim",
                    label="claim",
                    reason="dropped_entity",
                    count=1,
                    chunk_id=claim.chunk_id,
                )
            )
            continue
        valid_claims.append(
            claim.model_copy(
                update={
                    "about_indexes": [index_remap[i] for i in claim.about_indexes],
                    "holder_index": None
                    if claim.holder_index is None
                    else index_remap[claim.holder_index],
                }
            )
        )

    dropped_entities = len(result.entities) - len(valid_entities)
    dropped_relations = len(result.relations) - len(valid_relations)
    dropped.extend(
        DroppedCount(
            kind="entity",
            label=entity.label,
            reason="schema_validation",
            count=1,
            chunk_id=entity.chunk_id,
        )
        for entity in result.entities
        if entity.label not in entity_types_by_label
    )
    dropped.extend(
        DroppedCount(
            kind="relation",
            label=relation.label,
            reason="schema_validation",
            count=1,
            chunk_id=relation.chunk_id,
        )
        for relation in result.relations
        if (
            relation.source_index not in index_remap
            or relation.target_index not in index_remap
            or not schema.allows(
                relation.label,
                valid_entities[index_remap[relation.source_index]].label,
                valid_entities[index_remap[relation.target_index]].label,
            )
        )
    )
    if dropped_entities or dropped_relations or dropped_properties:
        logger.warning(
            "Dropped %d entities, %d relations and %d properties from %s "
            "that the schema does not declare",
            dropped_entities,
            dropped_relations,
            dropped_properties,
            result.extractor_name,
        )
    return result.model_copy(
        update={
            "entities": valid_entities,
            "relations": valid_relations,
            "claims": valid_claims,
            "dropped": dropped,
        }
    )


def _infer(
    model: object,
    text: str,
    main_schema: object,
    band_schema: object,
    settings: ExtractionSettings,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Run the gliner2 calls for one chunk on the calling thread.

    The main call reads entities at ``entity_threshold``. The schema carries a
    threshold for every relation, so the same call returns relations from
    ``relation_floor``. The band call reads entities at ``band_floor``, which
    lets the caller count the spans between the two thresholds. The two calls
    stay apart because gliner2 resolves overlap after it applies the
    threshold: a lower threshold can drop a span that the higher one keeps.

    Args:
        model: The GLiNER2.5 model.
        text: The chunk text.
        main_schema: The schema with entities and relations.
        band_schema: The entity-only schema for the band call.
        settings: Supplies both thresholds.

    Returns:
        The raw result of the main call, and of the band call. The band result
        is None when the band call raised.
    """
    raw = model.extract(  # ty: ignore[missing-attribute]
        text,
        main_schema,
        threshold=settings.entity_threshold,
        include_confidence=True,
        include_spans=True,
    )
    try:
        band_raw = model.extract(  # ty: ignore[missing-attribute]
            text,
            band_schema,
            threshold=settings.band_floor,
            include_confidence=True,
            include_spans=True,
        )
    except Exception:
        logger.warning(
            "Band inference failed; keeping the main result without band counts.",
            exc_info=True,
        )
        return raw, None
    return raw, band_raw


class ExtractorMissingExtraError(IngestionError):
    """An Extractor needs a package extra that is not installed.

    Attributes:
        component: The class name that needs the extra.
        extra: The package extra to install.
    """

    def __init__(self, component: str, extra: str) -> None:
        """Bind the offending component and the missing extra to the error."""
        super().__init__(
            f"{component!r} needs the {extra!r} extra: "
            f"pip install 'agentic-graphrag[{extra}]'"
        )
        self.component = component
        self.extra = extra


class UnparsableExtractionError(IngestionError):
    """The LLM replied, but the reply holds no JSON answer.

    BAML turns a reply it cannot read into an empty result instead of raising.
    This error tells that case apart from a model that answered "nothing found".

    Attributes:
        chunk_id: The chunk whose extraction failed.
    """

    def __init__(self, chunk_id: UUID) -> None:
        """Bind the chunk id to the error."""
        super().__init__(f"The LLM reply for chunk {chunk_id} holds no JSON answer.")
        self.chunk_id = chunk_id


_JSON_DECODER = json.JSONDecoder()


def _reply_holds_answer(reply: str) -> bool:
    """Return whether reply holds a JSON answer, even an empty one.

    A JSON object with an ``entities`` key counts, even inside prose. An empty
    list counts only when it is the whole reply, optionally in a code fence,
    because an empty list inside prose or a cut-off object is not an answer.
    """
    body = reply.strip().removeprefix("```json").removeprefix("```")
    if body.removesuffix("```").strip() == "[]":
        return True
    return _answer_object(reply) is not None


def _answer_object(reply: str) -> dict[str, object] | None:
    """Return the first JSON object with an ``entities`` key in reply, if any."""
    # Prose can surround the JSON, so every opening brace is tried.
    for start, char in enumerate(reply):
        if char != "{":
            continue
        try:
            value, _ = _JSON_DECODER.raw_decode(reply, start)
        except ValueError:
            continue
        if isinstance(value, dict) and "entities" in value:
            return value
    return None


def _last_reply(collector: object | None) -> str | None:
    """Return the raw text of the last reply a BAML collector recorded."""
    log = getattr(collector, "last", None)
    return getattr(log, "raw_llm_response", None)


def _reply_from_baml(raw: object) -> ExtractionReply:
    """Copy a parsed BAML reply into the shared reply model.

    BAML leaves an absent field as None, while the shared model uses "" so a
    bad item can be counted instead of failing the whole reply.
    """
    return ExtractionReply(
        entities=[
            ReplyEntity(
                label=entity.label or "",
                text=entity.text or "",
                description=entity.description or "",
                ref=getattr(entity, "entity_ref", None) or "",
                is_source_document=entity.is_source_document is True,
                properties=_raw_properties(entity),
                aliases=[
                    alias for alias in getattr(entity, "aliases", None) or [] if alias
                ],
            )
            for entity in getattr(raw, "entities", []) or []
        ],
        relations=[
            ReplyRelation(
                label=relation.label or "",
                source_text=relation.source_text or "",
                target_text=relation.target_text or "",
                source_ref=getattr(relation, "source_ref", None) or "",
                target_ref=getattr(relation, "target_ref", None) or "",
                quote=relation.quote or "",
            )
            for relation in (getattr(raw, "relations", []) or [])
        ],
        claims=[
            ReplyClaim(
                text=claim.text or "",
                sentences=getattr(claim, "sentences", None) or [],
                about=getattr(claim, "about", None) or [],
                holder=getattr(claim, "holder", None) or "",
                polarity=getattr(claim, "polarity", None) or "",
                modality=getattr(claim, "modality", None) or "",
            )
            for claim in (getattr(raw, "claims", []) or [])
        ],
    )


def _matches_source(name: str, source: SourceName | None) -> bool:
    """Require a shared word or number and an exact match for each number."""
    if source is None:
        return False
    title = source.title if source.title != source.file_name else None
    stem = PurePosixPath(source.file_name).stem if source.file_name else ""
    token = r"[^\W\d_]+|\d+"
    source_tokens = set(re.findall(token, f"{title or ''} {stem}".casefold()))
    name_tokens = set(re.findall(token, name.casefold()))
    return bool(name_tokens & source_tokens) and all(
        number in source_tokens for number in name_tokens if number.isdigit()
    )


def with_extraction_id(result: ExtractionResult) -> ExtractionResult:
    """Return the final result of one passage with one extraction id on its entities.

    The id hashes the passage id and the entities, relations and claims, so the same
    passage with the same content always gets the same id, and a changed
    extraction gets a new one. Scores, timing, extractor names and drop
    counts are left out.

    Args:
        result: The settled result of one passage, with relation indices into
            its own entity list.

    Returns:
        A copy of the result whose entities all carry the id. A result without
        entities is returned unchanged.
    """
    if not result.entities:
        return result
    canonical = json.dumps(
        {
            "chunk_id": str(result.entities[0].chunk_id),
            "entities": [
                {
                    "label": entity.label,
                    "text": entity.text,
                    "occurrence": entity.occurrence,
                    "properties": entity.properties,
                    "aliases": entity.extracted_aliases,
                }
                for entity in result.entities
            ],
            "relations": [
                {
                    "label": relation.label,
                    "source_index": relation.source_index,
                    "target_index": relation.target_index,
                    "quote": relation.quote,
                }
                for relation in result.relations
            ],
            "claims": [
                {
                    "text": claim.text,
                    "about_indexes": claim.about_indexes,
                    "holder_index": claim.holder_index,
                    "polarity": claim.polarity,
                    "modality": claim.modality,
                    "spans": [list(span) for span in claim.spans],
                }
                for claim in result.claims
            ],
        },
        sort_keys=True,
        default=str,
    )
    extraction_id = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    return result.model_copy(
        update={
            "entities": [
                entity.model_copy(update={"extraction_id": extraction_id})
                for entity in result.entities
            ]
        }
    )


def convert_reply(  # noqa: PLR0912, PLR0915
    reply: ExtractionReply,
    chunk: Chunk,
    schema: GraphSchema,
    *,
    source_name: SourceName | None = None,
) -> ExtractionResult:
    """Turn one typed reply into an extraction result for a single chunk.

    An entity keeps the span ``locate_mentions`` finds in ``chunk.text``. An
    item with a blank name or endpoint is counted as ``missing_field``, and
    one with an undeclared or blank label as ``unknown_label``. An entity
    whose text is not in the chunk is counted as ``not_in_text``, unless it is
    the single marked entity grounded in the title or file name. That entity has no
    character span. A relation is kept when both endpoints name kept entities
    and the schema allows the pair. Its quote is kept when the chunk holds it.
    A relation whose endpoint text is missing is counted as ``not_in_text`` or
    ``unresolved_endpoint``, and a disallowed pair as
    ``off_pattern``. Every item not kept produces one counted drop.

    A claim is kept when it has text, cites at least one sentence number that
    exists in ``chunk.text``, names at least one entity, and every ref it names
    (its about refs and its holder) resolves to exactly one kept entity. Its
    sentence numbers become the spans of the claim. A claim that fails a rule
    is dropped whole and counted under kind ``claim`` for the first rule it
    fails: ``missing_field``, ``bad_sentence``, ``missing_about``, ``bad_value``
    for an unknown polarity or modality, ``dropped_entity`` for a ref to an
    entity that was dropped, or ``bad_ref``.

    Args:
        reply: The model reply, already parsed into the shared reply model.
        chunk: The chunk the model read. Its id must be set.
        schema: The types extraction validates against.
        source_name: The title and file name that can ground one marked source entity.

    Returns:
        The entities, relations and drop counts for this chunk.

    Raises:
        ValueError: ``chunk.id`` is ``None``.
    """
    if chunk.id is None:
        raise ValueError("Chunk must have an id for extraction.")
    chunk_id = chunk.id
    dropped: Counter[tuple[DroppedKind, str, DroppedReason]] = Counter()
    declared_entity_labels = {entity.label for entity in schema.entities}
    spans = locate_mentions(
        [(entity.label, entity.text) for entity in reply.entities], chunk.text
    )
    present = {
        endpoint_key(entity.text)
        for entity, span in zip(reply.entities, spans, strict=True)
        if span is not None
    }
    absent_source_entities = [
        entity
        for entity, span in zip(reply.entities, spans, strict=True)
        if entity.text.strip()
        and entity.is_source_document
        and span is None
        and endpoint_key(entity.text) not in present
    ]
    source_entity = (
        absent_source_entities[0] if len(absent_source_entities) == 1 else None
    )
    if source_entity is not None and not _matches_source(
        source_entity.text, source_name
    ):
        source_entity = None
    checked: list[tuple[ReplyEntity, int | None, int | None]] = []
    for entity, span in zip(reply.entities, spans, strict=True):
        if not entity.text.strip():
            dropped[("entity", entity.label, "missing_field")] += 1
            continue
        if not entity.label.strip() or entity.label not in declared_entity_labels:
            dropped[("entity", entity.label, "unknown_label")] += 1
            continue
        if span is None and entity is not source_entity:
            dropped[("entity", entity.label, "not_in_text")] += 1
            continue
        start, end = span if span is not None else (None, None)
        checked.append((entity, start, end))
    refs_by_name: dict[tuple[str, str], set[str]] = {}
    for entity, _, _ in checked:
        if entity.ref:
            name = (entity.label, normalize_text(entity.text))
            refs_by_name.setdefault(name, set()).add(entity.ref)
    located: list[tuple[ReplyEntity, int | None, int | None, int]] = []
    name_counts: Counter[tuple[str, str]] = Counter()
    identities: set[tuple[str, str, str]] = set()
    for entity, start, end in checked:
        name = (entity.label, normalize_text(entity.text))
        refs = refs_by_name.get(name, set())
        # An entry without a ref cannot be placed once its name has a ref, so
        # it is dropped and counted, whichever entry comes first.
        if not entity.ref and refs:
            dropped[("entity", entity.label, "ambiguous_endpoint")] += 1
            continue
        if (*name, entity.ref) in identities:
            continue
        identities.add((*name, entity.ref))
        name_counts[name] += 1
        located.append((entity, start, end, name_counts[name]))
    entities: list[ExtractedEntity] = []
    for entity, start, end, occurrence in located:
        properties = dict(entity.properties)
        if entity.description.strip():
            properties["description"] = entity.description
        aliases = [mention_key(alias) for alias in entity.aliases]
        grounded = [a for a in aliases if a and occurrences(a, chunk.text)]
        if missing := len([a for a in aliases if a]) - len(grounded):
            dropped[("property", entity.label, "ungrounded_alias")] += missing
        entities.append(
            ExtractedEntity(
                chunk_id=chunk_id,
                label=entity.label,
                text=entity.text if start is None else chunk.text[start:end],
                char_start=start,
                char_end=end,
                properties=properties,
                occurrence=occurrence,
                extracted_aliases=list(dict.fromkeys(grounded)),
            )
        )
    _log_missing_required_properties(chunk_id, entities, schema)
    text_index: dict[str, list[int]] = {}
    ref_index: dict[str, list[int]] = {}
    for index, (entity, _, _, _) in enumerate(located):
        text_index.setdefault(endpoint_key(entity.text), []).append(index)
        if entity.ref:
            ref_index.setdefault(entity.ref, []).append(index)

    relations: list[ExtractedRelation] = []
    seen_edges: set[tuple[str, int, int]] = set()
    seen_rejections: set[tuple[str, str, str, str, str]] = set()
    declared = {relation.label for relation in schema.relations}
    # A repeated relation can hold the only quote that is really in the chunk.
    quotes: dict[tuple[str, int, int], str] = {}
    parsed: list[tuple[str, int, int]] = []
    for relation in reply.relations:
        if not relation.source_text.strip() or not relation.target_text.strip():
            dropped[("relation", relation.label, "missing_field")] += 1
            continue
        if not relation.label.strip() or relation.label not in declared:
            dropped[("relation", relation.label, "unknown_label")] += 1
            continue
        source_candidates, source_failure = _resolve_end(
            relation.source_text, relation.source_ref, text_index, ref_index, located
        )
        target_candidates, target_failure = _resolve_end(
            relation.target_text, relation.target_ref, text_index, ref_index, located
        )
        if source_failure is not None or target_failure is not None:
            failure = source_failure or target_failure
            if failure is not None:
                dropped[("relation", relation.label, failure)] += 1
            continue
        if not source_candidates or not target_candidates:
            source_present = endpoint_key(relation.source_text) in present
            target_present = endpoint_key(relation.target_text) in present
            reason: DroppedReason = (
                "unresolved_endpoint"
                if source_present and target_present
                else "not_in_text"
            )
            dropped[("relation", relation.label, reason)] += 1
            continue
        source_key = endpoint_key(relation.source_text)
        if (
            source_key == endpoint_key(relation.target_text)
            and len(text_index.get(source_key, [])) == 1
        ):
            continue
        chosen = _first_pair_matching(
            source_candidates,
            target_candidates,
            located,
            lambda source, target, label=relation.label: schema.allows(
                label, source, target
            ),
        )
        if chosen is None:
            rejection = (
                relation.label,
                located[source_candidates[0]][0].label,
                source_key,
                located[target_candidates[0]][0].label,
                endpoint_key(relation.target_text),
            )
            if rejection in seen_rejections:
                continue
            seen_rejections.add(rejection)
            dropped[("relation", relation.label, "off_pattern")] += 1
            continue
        edge = (relation.label, *chosen)
        quote = quoted_text(relation.quote, chunk.text)
        if quote and edge not in quotes:
            quotes[edge] = quote
        parsed.append(edge)

    for edge in parsed:
        if edge in seen_edges:
            continue
        seen_edges.add(edge)
        relations.append(
            ExtractedRelation(
                chunk_id=chunk_id,
                label=edge[0],
                source_index=edge[1],
                target_index=edge[2],
                extractors=["llm"],
                quote=quotes.get(edge, ""),
            )
        )

    # The index of an entity in ``located`` equals its index in ``entities``.
    sentences = sentence_spans(chunk.text)
    claims: list[ExtractedClaim] = []
    for reply_claim in reply.claims:
        if not reply_claim.text.strip() or not reply_claim.sentences:
            dropped[("claim", "claim", "missing_field")] += 1
            continue
        numbers = sorted(set(reply_claim.sentences))
        if numbers[0] < 1 or numbers[-1] > len(sentences):
            dropped[("claim", "claim", "bad_sentence")] += 1
            continue
        if not reply_claim.about:
            dropped[("claim", "claim", "missing_about")] += 1
            continue
        if reply_claim.polarity is None or reply_claim.modality is None:
            dropped[("claim", "claim", "bad_value")] += 1
            continue
        polarity = reply_claim.polarity.strip().lower()
        modality = reply_claim.modality.strip().lower()
        if polarity not in ("", "affirmed", "negated") or (
            modality and modality not in get_args(ClaimModality)
        ):
            dropped[("claim", "claim", "bad_value")] += 1
            continue
        about_resolved = [
            _resolve_claim_ref(ref, ref_index, reply.entities)
            for ref in reply_claim.about
        ]
        holder = reply_claim.holder
        # None marks a holder that was not text, which the blank ref refuses.
        holder_resolved = (
            (None, None)
            if holder is not None and not holder.strip()
            else _resolve_claim_ref(holder or "", ref_index, reply.entities)
        )
        failure = next(
            (
                reason
                for _, reason in [*about_resolved, holder_resolved]
                if reason is not None
            ),
            None,
        )
        if failure is not None:
            dropped[("claim", "claim", failure)] += 1
            continue
        claims.append(
            ExtractedClaim(
                chunk_id=chunk_id,
                text=" ".join(reply_claim.text.split()),
                about_indexes=sorted(
                    {index for index, _ in about_resolved if index is not None}
                ),
                holder_index=holder_resolved[0],
                polarity="negated" if polarity == "negated" else "affirmed",
                modality=cast(ClaimModality, modality or "asserted"),
                spans=[sentences[number - 1] for number in numbers],
            )
        )

    used = {
        index
        for relation in relations
        for index in (relation.source_index, relation.target_index)
    }
    for claim in claims:
        used.update(claim.about_indexes)
        if claim.holder_index is not None:
            used.add(claim.holder_index)
    kept = [
        index
        for index, (entity, _, _, _) in enumerate(located)
        if not entity.is_source_document or index in used
    ]
    if len(kept) < len(entities):
        new_index = {old: new for new, old in enumerate(kept)}
        entities = [entities[index] for index in kept]
        relations = [
            relation.model_copy(
                update={
                    "source_index": new_index[relation.source_index],
                    "target_index": new_index[relation.target_index],
                }
            )
            for relation in relations
        ]
        claims = [
            claim.model_copy(
                update={
                    "about_indexes": sorted(
                        new_index[index] for index in claim.about_indexes
                    ),
                    "holder_index": None
                    if claim.holder_index is None
                    else new_index[claim.holder_index],
                }
            )
            for claim in claims
        ]

    return ExtractionResult(
        entities=entities,
        relations=relations,
        claims=claims,
        dropped=[
            DroppedCount(
                kind=kind, label=label, reason=reason, count=count, chunk_id=chunk_id
            )
            for (kind, label, reason), count in sorted(dropped.items())
        ],
        extractor_name="baml",
    )


class Extractor(ABC):
    """Reads one chunk and returns the entities, relations and claims it contains.

    Note:
        Subclass this class to provide custom extraction. ``Graph`` awaits
        ``extract`` once for each chunk. ``GlinerExtractor`` is a local
        extractor. ``LLMExtractor`` marks the LLM role: ``Graph`` gives it only
        the weakest chunks, as ``llm_extractor``. ``Graph`` drops any entity or
        relation whose label the schema does not declare, and logs the count.

        ``Graph`` runs up to ``max_concurrency`` ``extract`` calls at the same
        time. An extractor that is not safe to call from several tasks at once
        sets ``max_concurrency`` to 1 or makes its calls take turns itself, for
        example with an ``asyncio.Lock``.

    Attributes:
        max_concurrency: The most ``extract`` calls that run at once for one
            batch of chunks. Must be positive.
    """

    max_concurrency: int = 8

    @abstractmethod
    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Extract entities and relations from one chunk.

        Args:
            chunk: The chunk to read. Only ``chunk.text`` and ``chunk.id`` are used.
            schema: The entity/relation types to extract. Every returned entity's
                ``label`` and relation's ``label`` must be declared in this schema.

        Returns:
            The entities and relations this call found, in extraction order.
        """


class LLMExtractor(ABC):
    """LLM role that may receive entities found by an earlier extractor."""

    max_concurrency: int | None = None

    @abstractmethod
    async def extract(
        self,
        chunk: Chunk,
        schema: GraphSchema,
        candidates: Sequence[ExtractedEntity] | None = None,
        *,
        source_name: SourceName | None = None,
    ) -> ExtractionResult:
        """Extract entities and relations from one chunk.

        Args:
            chunk: The chunk to read.
            schema: The entity and relation types to extract.
            candidates: Entities found by an earlier extractor. Escalation may
                pass them for review; an implementation may ignore them.
            source_name: The title and file name for references to the document itself.

        Returns:
            The entities and relations found in the chunk.
        """


class ExtractionLLMSettings(BaseSettings):
    """Env-backed LLM client configuration for the extraction role.

    Attributes:
        clients: The LLM clients to use. One element for a single provider.
            More than one is composed per ``strategy``.
        strategy: How to compose multiple clients. Ignored with one client.
        retry: Retry configuration applied to the extraction LLM call.

    Env prefix: ``EXTRACTION_LLM_``.
    """

    model_config = SettingsConfigDict(
        env_prefix="EXTRACTION_LLM_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    clients: list[LLMClientConfig]
    strategy: Literal["single", "fallback", "round_robin"] = "single"
    retry: RetryConfig = Field(default_factory=RetryConfig)

    @classmethod
    def from_openai_compatible_env(cls) -> "ExtractionLLMSettings":
        """Build settings from a generic OpenAI-compatible endpoint.

        Reads ``LLM_BASE_URL``, ``LLM_API_KEY``, and ``LLM_MODEL_NAME`` from the
        environment or ``.env``, so the model name is never hardcoded. Raises
        ``RuntimeError`` when the required variables are not all set.

        Returns:
            Settings pointing at one ``openai-generic`` client.
        """
        load_dotenv(dotenv_path=".env")
        base_url = os.environ.get("LLM_BASE_URL")
        api_key = os.environ.get("LLM_API_KEY")
        model = os.environ.get("LLM_MODEL_NAME")
        if not base_url or not model:
            raise RuntimeError(
                "from_openai_compatible_env needs LLM_BASE_URL and LLM_MODEL_NAME set."
            )
        client = LLMClientConfig(
            name="openai-generic",
            provider="openai-generic",
            model=model,
            api_key=api_key,
            base_url=base_url,
        )
        return cls(clients=[client])


def load_extraction_llm_settings() -> ExtractionLLMSettings | None:
    """Return extraction LLM settings, or None when no endpoint is configured.

    ``EXTRACTION_LLM_*`` is read first. Only a missing client list falls back
    to ``LLM_BASE_URL``, ``LLM_API_KEY`` and ``LLM_MODEL_NAME``.

    Returns:
        Settings for the configured endpoint, or None when neither source is set.

    Raises:
        SettingsError: The configured client list cannot be decoded.
        ValidationError: A supplied setting is invalid.
    """
    try:
        return ExtractionLLMSettings()
    except ValidationError as error:
        if any(
            detail["type"] != "missing" or detail["loc"] != ("clients",)
            for detail in error.errors()
        ):
            raise
    try:
        return ExtractionLLMSettings.from_openai_compatible_env()
    except RuntimeError:
        return None


class GlinerExtractor(Extractor):
    """Extracts entities and relations with a local GLiNER2.5 model.

    The model runs in this process, so extraction needs no LLM key. It loads on
    first use and one load serves concurrent calls. Inference calls run one at a
    time on one worker thread. A call cancelled while it waits for its turn never
    starts, and one cancelled mid-inference leaves the next call waiting until the
    inference ends. The first load downloads the weights from Hugging Face unless
    ``model`` is passed. Needs the ``extract`` extra.

    One model call reads the whole schema: every entity type and every relation,
    each with its description. Entities need ``settings.entity_threshold``.
    Relations need ``settings.relation_threshold`` and must match a pattern of
    the schema, where a pattern also accepts the child types of its labels. When
    the model returns the same words under a parent type and a child type, the
    label with the higher score is kept. Every kept entity and relation carries
    its confidence.

    The extractor reports what it dropped as counts in the result: relations
    below the threshold, that match no pattern, or whose endpoint is not a kept
    entity. It also makes a second model call at ``settings.band_floor`` and
    counts entity spans that score between that floor and the entity threshold
    and do not overlap a kept entity.

    The model reports spans and types only, so extracted entities carry no
    property values. The result sets ``needs_properties`` when a kept entity has
    a type that declares properties. Chunks of the default size fit the model in
    one pass.

    Args:
        settings: Model name, data type and thresholds. Defaults to
            ``ExtractionSettings()``, loaded from the environment or ``.env``.
        model: An already-built GLiNER2.5 model.
        tracer: Opens ``agrag.extraction.gliner`` and
            ``agrag.extraction.model_load`` spans. ``None`` opens no recorded
            span.

    Attributes:
        settings: The checkpoint, precision and thresholds used by extraction.
    """

    # Inference runs on one worker thread, so extra concurrent calls only queue.
    max_concurrency = 1

    def __init__(
        self,
        *,
        settings: ExtractionSettings | None = None,
        model: object | None = None,
        tracer: Tracer | None = None,
    ) -> None:
        """Create an extractor from settings or an already-built model."""
        self.settings = settings if settings is not None else ExtractionSettings()
        self._model = model
        self._tracer = tracer
        self._load_task: asyncio.Task[object] | None = None
        self._inference_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="gliner"
        )

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Extract with the local GLiNER2.5 model.

        Args:
            chunk: The chunk to read. Only ``chunk.text`` and ``chunk.id`` are used.
            schema: The entity and relation types to extract.

        Returns:
            The normalized entities and relations found in the chunk.

        Raises:
            ExtractorMissingExtraError: The ``extract`` package extra is not
                installed.
            ValueError: ``chunk.id`` is ``None``.
        """
        if chunk.id is None:
            raise ValueError("Chunk must have an id for extraction.")
        with get_tracer(self._tracer).start_as_current_span(
            "agrag.extraction.gliner",
            attributes={"agrag.chunk_id": str(chunk.id)},
        ) as span:
            model = await self._load_model()
            settings = self.settings
            main_schema = self._build_schema(model, schema, band=False)
            band_schema = self._build_schema(model, schema, band=True)
            # Unlike asyncio.to_thread, run_in_executor does not copy the context,
            # so copy it here to keep the active trace span in the inference thread.
            raw, band_raw = await asyncio.get_running_loop().run_in_executor(
                self._inference_executor,
                partial(
                    contextvars.copy_context().run,
                    _infer,
                    model,
                    chunk.text,
                    main_schema,
                    band_schema,
                    settings,
                ),
            )
            result = decode_gliner(raw, band_raw, chunk, schema, settings)
            span.set_attribute("agrag.entities_extracted", len(result.entities))
            span.set_attribute("agrag.relations_extracted", len(result.relations))
            span.set_attribute(
                "agrag.dropped_extracted", sum(d.count for d in result.dropped)
            )
            return result

    async def _load_model(self) -> object:
        """Return the cached model, loading it once even under concurrent calls.

        All callers await the same shared task via asyncio.shield, so a
        cancelled waiter does not stop or hide the load: the worker thread
        asyncio.to_thread starts keeps running regardless of the cancellation
        (Python cannot interrupt a running thread), and shield keeps the task
        itself alive for a later caller to discover through self._load_task
        and await afresh. A lock alone doesn't give this — cancelling a waiter
        parked on `async with lock` releases the lock while the abandoned
        thread keeps running unobserved, so a second caller starts a second
        load. A load that raises clears self._load_task so the next call
        retries instead of reusing a broken one.
        """
        if self._model is not None:
            return self._model
        if self._load_task is None:
            self._load_task = asyncio.ensure_future(
                asyncio.to_thread(self._ensure_model)
            )
        task = self._load_task
        try:
            model = await asyncio.shield(task)
        except Exception:
            # CancelledError is a BaseException, not caught here, so a
            # cancelled waiter leaves self._load_task in place for others.
            if self._load_task is task:
                self._load_task = None
            raise
        if self._load_task is task:
            self._load_task = None
        self._model = model
        return model

    def _ensure_model(self) -> object:
        """Return the cached model, building it from settings on first call."""
        if self._model is not None:
            return self._model
        try:
            from gliner2 import AutoExtractor  # noqa: PLC0415
        except ImportError as exc:
            raise ExtractorMissingExtraError("GlinerExtractor", "extract") from exc
        with get_tracer(self._tracer).start_as_current_span(
            "agrag.extraction.model_load",
            attributes={"agrag.model": self.settings.model_name},
        ):
            model = AutoExtractor.from_pretrained(self.settings.model_name)
            if self.settings.dtype != "fp32":
                model.quantize(self.settings.dtype)
            self._model = model
            logger.info(
                "Loaded GLiNER model %s (dtype=%s, entity_threshold=%s, "
                "label_thresholds=%s).",
                self.settings.model_name,
                self.settings.dtype,
                self.settings.entity_threshold,
                self.settings.label_thresholds,
            )
        return self._model

    def _build_schema(
        self, model: object, schema: GraphSchema, *, band: bool
    ) -> object:
        """Return a GLiNER2.5 schema object built from the types of schema.

        GLiNER2.5 takes a label -> description mapping, so each description
        reaches the model as guidance. A label with an entry in
        ``settings.label_thresholds`` gets its own entity threshold. Every
        relation gets a threshold of ``relation_floor``, or less when its label
        threshold is lower, so the model returns relations that score below the
        relation cut and the caller can report them. Every declared entity type
        is listed, parents and children alike, so the model sees both labels.

        Args:
            model: The GLiNER2.5 model.
            schema: The schema to read.
            band: Whether to build the entity-only schema for the band call. It
                has no label thresholds, so all labels read at the call
                threshold.
        """
        settings = self.settings
        builder = model.create_schema()  # ty: ignore[missing-attribute]
        entities: dict[str, str | dict[str, object]] = {}
        for entity in schema.entities:
            override = None if band else settings.label_thresholds.get(entity.label)
            entities[entity.label] = (
                entity.description
                if override is None
                else {"description": entity.description, "threshold": override}
            )
        builder = builder.entities(entities)
        if band:
            return builder
        relations = {
            relation.label: {
                "description": relation.description,
                "threshold": min(
                    settings.relation_floor,
                    settings.label_thresholds.get(
                        relation.label, settings.relation_floor
                    ),
                ),
            }
            for relation in schema.relations
        }
        return builder.relations(relations)


class BAMLExtractor(LLMExtractor):
    """Extract entities and relations with an LLM through a typed BAML function.

    The extractor calls ``ExtractEntitiesAndRelations`` on the clients in
    ``ExtractionLLMSettings`` and retries failed calls with the backoff from
    its configuration. The prompt lists each declared entity and relation type
    with its description, and every allowed relation pair. The model answers
    with labels and names only. The extractor finds each name in the chunk text
    and drops a name that is not there. The reply type accepts any string
    label, so an undeclared label, a missing label or a missing field is
    counted as a drop instead of disappearing inside BAML. When an entity type
    declares properties, the model also fills a ``properties`` value for each
    entity. A reply that holds no JSON answer raises
    ``UnparsableExtractionError``. Needs a reachable LLM endpoint.

    Args:
        settings: LLM client configuration. Uses the extraction client list or
            OpenAI-compatible endpoint when omitted. Ignored when ``client`` is
            given. An injected client also disables ``settings.retry`` because
            its caller owns retry behavior.
        client: An already-built BAML client exposing
            ``ExtractEntitiesAndRelations``.
        tracer: Opens ``agrag.extraction.baml`` and ``agrag.llm.call`` spans.
            ``None`` opens no recorded span.
        include_heading_path: Whether to pass the chunk's heading path as a
            separate ``section`` line. The heading is never searched for
            mentions, so an entity found only in the heading is dropped; only
            this extractor uses heading context.
    """

    def __init__(
        self,
        *,
        settings: "ExtractionLLMSettings | None" = None,
        client: object | None = None,
        tracer: Tracer | None = None,
        include_heading_path: bool = True,
    ) -> None:
        """Create an extractor from settings or an already-built BAML client."""
        self.settings = settings
        self._client = client
        self._tracer = tracer
        self._include_heading_path = include_heading_path

    @property
    def include_heading_path(self) -> bool:
        """Whether the chunk's heading path is sent to the model as context."""
        return self._include_heading_path

    async def extract(
        self,
        chunk: Chunk,
        schema: GraphSchema,
        candidates: Sequence[ExtractedEntity] | None = None,
        *,
        source_name: SourceName | None = None,
    ) -> ExtractionResult:
        """Extract with an LLM call through the configured ClientRegistry.

        Args:
            chunk: The chunk to read. Only ``chunk.text`` and ``chunk.id`` are used.
            schema: The entity and relation types to extract.
            candidates: Entities an earlier extractor found. They are listed in
                the prompt for the model to check. None or empty gives the
                prompt without that list.
            source_name: The title and file name for references to the document itself.

        Returns:
            The entities and relations found in the chunk. An empty result means
            the model answered with no entities or relations.

        Raises:
            RuntimeError: No LLM endpoint is configured.
            UnparsableExtractionError: The reply holds no JSON answer, such as
                prose or a cut-off object.
            ValueError: ``chunk.id`` is ``None``.
        """
        if chunk.id is None:
            raise ValueError("Chunk must have an id for extraction.")
        chunk_id = chunk.id
        with get_tracer(self._tracer).start_as_current_span(
            "agrag.extraction.baml",
            attributes={"agrag.chunk_id": str(chunk.id)},
        ) as span:
            if self._client is not None:
                client = self._client
                baml_options: BamlCallOptions = {}
                retry = NO_RETRY
            else:
                from agrag.llm.client_registry import (  # noqa: PLC0415
                    build_client_registry,
                )

                client = self._default_client()
                settings = self.settings or load_extraction_llm_settings()
                if settings is None:
                    raise RuntimeError(
                        "Extraction needs LLM settings: set EXTRACTION_LLM_CLIENTS, "
                        "or LLM_BASE_URL and LLM_MODEL_NAME."
                    )
                registry = build_client_registry(
                    settings.clients,
                    strategy=settings.strategy,
                    request_timeout_ms=settings.retry.request_timeout_ms,
                )
                baml_options = {"client_registry": registry}
                retry = settings.retry
            section = chunk.section_label() if self._include_heading_path else None
            span.set_attribute("agrag.extraction.heading_context", section is not None)
            call_options: BamlCallOptions = {
                **baml_options,
                "tb": _type_builder_for(schema),
            }
            candidate_specs = _candidate_specs(candidates)
            entity_types, relation_types = _prompt_type_lists(schema)
            # The collector keeps the raw reply, which BAML does not return
            # when it parses the reply to an empty result. It is added even when
            # tracing is off, because the unparsable check depends on it.
            reply_log = new_collector()

            def attempt(options: dict[str, Any]) -> Awaitable[object]:
                """Run one call, adding a collector that keeps the raw reply."""
                if reply_log is not None:
                    existing = options.get("collector")
                    collectors = [] if existing is None else [existing]
                    options = {**options, "collector": [*collectors, reply_log]}
                return client.ExtractEntitiesAndRelations(  # ty: ignore[missing-attribute]
                    numbered_sentences(chunk.text),
                    section,
                    candidate_specs,
                    entity_types,
                    relation_types,
                    source_name.prompt_text() if source_name else None,
                    options,
                )

            # ponytail: retries every exception except the BAML error types
            # call_with_retry recognizes as permanently unretryable (an invalid
            # argument or a non-429 4xx); narrow further if that proves noisy.
            raw = await call_with_retry(
                attempt,
                retry,
                options=call_options,
                tracer=self._tracer,
                function="ExtractEntitiesAndRelations",
            )
            reply_text = _last_reply(reply_log)
            typed_reply = _reply_from_baml(raw)
            # BAML leaves unreadable list items out and rounds numbers, which
            # would keep a claim without one of its sources. The raw JSON, when
            # the reply is valid JSON, still shows them.
            answer = _answer_object(reply_text) if reply_text else None
            if answer is not None:
                strict_reply, _ = validate_extraction_reply(answer)
                if strict_reply is not None:
                    typed_reply = typed_reply.model_copy(
                        update={"claims": strict_reply.claims}
                    )
            # The parsed object decides, not the located entities: a reply whose
            # names the chunk does not hold is still an answer.
            # A cut-off reply parses into items with blank fields, so only a
            # complete item counts as parsed.
            nothing_parsed = not (
                any(item.label and item.text for item in typed_reply.entities)
                or any(
                    item.label and item.source_text and item.target_text
                    for item in typed_reply.relations
                )
                or any(
                    item.text.strip() and item.sentences for item in typed_reply.claims
                )
            )
            if (
                nothing_parsed
                and reply_text is not None
                and not _reply_holds_answer(reply_text)
            ):
                span.set_attribute("agrag.extraction.unparsable", True)
                raise UnparsableExtractionError(chunk_id)
            result = validate_extraction(
                convert_reply(typed_reply, chunk, schema, source_name=source_name),
                schema,
            )
            span.set_attribute("agrag.entities_extracted", len(result.entities))
            span.set_attribute("agrag.relations_extracted", len(result.relations))
            span.set_attribute(
                "agrag.dropped_extracted", sum(d.count for d in result.dropped)
            )
            return result

    def _default_client(self) -> object:
        """Return the default generated BAML client."""
        from agrag.llm.baml_client import b  # noqa: PLC0415

        return b
