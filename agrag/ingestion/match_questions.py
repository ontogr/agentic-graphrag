"""Show match questions, ask a server LLM, and store what was asked."""

import asyncio
import itertools
import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.common.data_models.client_enrichment import PendingItem
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.match_question import MatchQuestion, match_pair_id
from agrag.common.fingerprint import fingerprint_of
from agrag.cypher.match_questions import (
    delete_match_questions_query,
    entity_passages_query,
    entity_relations_query,
    write_match_questions_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion._mentions import mention_key, occurrences
from agrag.ingestion.extract import load_extraction_llm_settings
from agrag.llm.retry import call_with_retry
from agrag.observability import get_tracer, record_swallowed_exception


logger = logging.getLogger(__name__)

QUESTIONS_PER_CALL = 20
DEFAULT_LLM_CONCURRENCY = 2
_PASSAGE_CHARS = 300
_DESCRIPTION_CHARS = 700
_RELATION_LINES = 5

QuestionView = tuple[MatchQuestion, dict[str, object]]
"""A question with the candidates that still exist, and the input shown for it."""

_Passage = tuple[str, list[str], str]
"""The text of a passage, the names of the entities it mentions, and the text of
the passage before it in the same document version."""

_Relation = tuple[UUID, UUID, str, str, str, str]
"""Source id, target id, relation type, source name, target name and quote."""


def content_version(view: dict[str, object]) -> str:
    """Return the version of a question's input, which covers all that is shown."""
    return fingerprint_of(view)


async def build_cards(
    graph_store: GraphStore | GraphStoreTransaction,
    anchors: Sequence[UUID],
    *,
    numbers: Mapping[UUID, int] | None = None,
) -> dict[UUID, dict[str, object]]:
    """Build the card that shows the group of each anchor.

    Args:
        graph_store: Where the entities live.
        anchors: The entities to show. Each card covers the whole group of its
            anchor.
        numbers: The card number of every entity behind the cards. With numbers,
            an end on a card is named with its number, and a relation that joins
            two cards is shown only on the card with the lower number. Without
            numbers, no relation joins two cards.

    Returns:
        The card of each anchor that exists, keyed by the anchor's id.
    """
    anchored = await load_entities(graph_store, anchors)
    if not anchored:
        return {}
    groups = await read_entity_groups(graph_store, list(anchored))
    member_ids = list(
        dict.fromkeys(
            member for group in groups.values() for member in group.member_ids
        )
    )
    entities = await load_entities(graph_store, member_ids)
    rows = await graph_store.execute_read(
        entity_passages_query(), {"ids": [str(item) for item in member_ids]}
    )
    passages: dict[UUID, list[_Passage]] = {}
    for row in rows:
        passages.setdefault(UUID(str(row["entity_id"])), []).append(
            (
                str(row["text"] or ""),
                [str(name) for name in row["names"]],
                str(row["previous_text"] or ""),
            )
        )
    relation_rows = await graph_store.execute_read(
        entity_relations_query(), {"ids": [str(item) for item in member_ids]}
    )
    relations: list[_Relation] = [
        (
            UUID(str(row["source_id"])),
            UUID(str(row["target_id"])),
            str(row["relation_type"]),
            str(row["source_name"]),
            str(row["target_name"]),
            str(row["quotes"][0]).partition(" ")[2],
        )
        for row in relation_rows
    ]
    card_numbers = numbers or {}
    cards: dict[UUID, dict[str, object]] = {}
    for anchor_id, entity in anchored.items():
        group = groups.get(anchor_id)
        ordered = list(group.member_ids) if group else [anchor_id]
        members = set(ordered)
        others = [member for member in ordered if member != anchor_id]
        member_entities = [
            entities[member] for member in [anchor_id, *others] if member in entities
        ]
        passage_members = [
            (mention_key(entity.name), passages.get(anchor_id, [])),
            *(
                (mention_key(entities[member].name), passages.get(member, []))
                for member in others
                if member in entities
            ),
        ]
        cards[anchor_id] = {
            "name": entity.name,
            "other_names": sorted(
                {member.name for member in member_entities} - {entity.name}
            ),
            "description": _description(
                [
                    str(member.properties.get("description") or "")
                    for member in member_entities
                ]
            ),
            "passage": _passage(passage_members),
            "relations": _relation_lines(
                members, relations, card_numbers, card_numbers.get(anchor_id)
            ),
        }
    return cards


def _description(descriptions: Sequence[str]) -> str:
    """Join distinct descriptions with " | " up to 700 characters.

    The first description is kept even when it is longer than the limit.
    """
    shown = ""
    for text in dict.fromkeys(item.strip() for item in descriptions if item.strip()):
        joined = f"{shown} | {text}" if shown else text
        if shown and len(joined) > _DESCRIPTION_CHARS:
            break
        shown = joined
    return shown


async def view_questions(
    graph_store: GraphStore | GraphStoreTransaction,
    questions: Sequence[MatchQuestion],
    *,
    schema: GraphSchema,
) -> list[QuestionView]:
    """Build what a model or client sees for each question.

    Candidates are numbered from 1, most similar first. A candidate that no
    longer exists is left out, and so is a question with no entity or candidate.

    Args:
        graph_store: Where the entities live.
        questions: The questions to show.
        schema: Names the type each entity is shown as.

    Returns:
        The views, in the order of ``questions``.
    """
    ids = list(
        dict.fromkeys(
            entity_id
            for question in questions
            for entity_id in (
                question.entity_id,
                *(item.entity_id for item in question.candidates),
            )
        )
    )
    if not ids:
        return []
    entities = await load_entities(graph_store, ids)
    cards = await build_cards(graph_store, ids)

    views: list[QuestionView] = []
    for question in questions:
        entity = entities.get(question.entity_id)
        candidates = sorted(
            (item for item in question.candidates if item.entity_id in entities),
            key=lambda item: (-item.similarity, str(item.entity_id)),
        )
        if entity is None or not candidates:
            continue
        views.append(
            (
                MatchQuestion(entity_id=entity.id, candidates=candidates),
                {
                    "type": schema.visible_type(entity.label) or entity.label,
                    "entity": {"number": 0, **cards[entity.id]},
                    "candidates": [
                        {"number": number, **cards[item.entity_id]}
                        for number, item in enumerate(candidates, 1)
                    ],
                },
            )
        )
    return views


def _relation_lines(
    members: set[UUID],
    relations: Sequence[_Relation],
    numbers: Mapping[UUID, int],
    number: int | None,
) -> list[str]:
    """Return up to five relation lines for the card of one group.

    A line that joins this card to a card with a higher number comes first,
    sorted. A line that joins it to a card with a lower number is left out, since
    that card shows it. The other lines follow, one of each relation type in turn,
    and each type is sorted.

    Args:
        members: The entities of the group.
        relations: The stated relations that touch the question's entities.
        numbers: The card number of every entity behind the cards.
        number: The number of this card, or None when cards have no numbers.

    Returns:
        The lines, as ``Source TYPE Target: "quote"``.
    """
    joins: list[str] = []
    by_type: dict[str, list[str]] = {}
    for source, target, relation_type, source_name, target_name, quote in relations:
        if source not in members and target not in members:
            continue
        source_number = numbers.get(source)
        target_number = numbers.get(target)
        line = (
            f"{_numbered(source_name, source_number)} {relation_type} "
            f'{_numbered(target_name, target_number)}: "{quote}"'
        )
        if (
            source_number is not None
            and target_number is not None
            and source_number != target_number
        ):
            if min(source_number, target_number) == number:
                joins.append(line)
            continue
        by_type.setdefault(relation_type, []).append(line)
    rounds = itertools.zip_longest(
        *(sorted(set(by_type[relation_type])) for relation_type in sorted(by_type))
    )
    others = [line for round_ in rounds for line in round_ if line is not None]
    return [*sorted(set(joins)), *others][:_RELATION_LINES]


def _numbered(name: str, number: int | None) -> str:
    """Return a name followed by its card number, when it has one."""
    return name if number is None else f"{name} ({number})"


def _inside_longer_name(
    span: tuple[int, int], key: str, names: Sequence[str], text: str
) -> bool:
    """Return whether a match of key lies inside a longer name in the text."""
    start, end = span
    for name in names:
        longer = mention_key(name)
        if len(longer) <= len(key):
            continue
        if any(
            first <= start and end <= last for first, last in occurrences(longer, text)
        ):
            return True
    return False


def _passage(members: Sequence[tuple[str, Sequence[_Passage]]]) -> str:
    """Return about 300 characters of text around a name of the group.

    The members are tried in order, and each one's passages in document order.
    The excerpt is cut around the first place where a member's name stands
    alone, that is not inside a longer name of the same passage. Without such a
    place, it is cut around the anchor's first occurrence in its first passage,
    or at the start of that passage.

    When the window reaches the start of the passage, its unused part is filled
    from the end of the passage before it, with " ... " between the two.
    Passages do not overlap, so nothing is repeated.

    Args:
        members: The name key and the passages of each member, the anchor first.

    Returns:
        The excerpt, or "" when the anchor has no passage.
    """
    places = (
        (text, previous, start)
        for key, passages in members
        for text, names, previous in passages
        for start, end in occurrences(key, text)
        if not _inside_longer_name((start, end), key, names, text)
    )
    anchor_key, anchor_passages = members[0]
    if place := next(places, None):
        text, previous, position = place
    elif anchor_passages:
        text, _, previous = anchor_passages[0]
        spans = occurrences(anchor_key, text)
        position = spans[0][0] if spans else 0
    else:
        return ""
    half = _PASSAGE_CHARS // 2
    if position >= half or not previous:
        start = max(0, position - half)
        return text[start : start + _PASSAGE_CHARS]
    shown = text[: position + half]
    room = _PASSAGE_CHARS - len(shown)
    tail = previous[max(0, len(previous) - room) :]
    return f"{tail} ... {shown}" if tail else shown


async def ask_llm(
    views: Sequence[QuestionView],
    *,
    schema: GraphSchema,
    concurrency: int = DEFAULT_LLM_CONCURRENCY,
    tracer: Tracer | None = None,
) -> tuple[dict[UUID, list[int]], int]:
    """Ask the configured server LLM, several questions per call.

    Args:
        views: The questions to ask.
        schema: Supplies the type descriptions.
        concurrency: Maximum calls at a time.
        tracer: Traces the calls.

    Returns:
        The chosen list numbers by asking entity, and the number of failed calls.
        A question without an answer is absent. Without LLM settings nothing is
        asked.
    """
    if not views:
        return {}, 0
    settings = load_extraction_llm_settings()
    if settings is None:
        return {}, 0
    from agrag.llm import client_registry  # noqa: PLC0415
    from agrag.llm.baml_client import b  # noqa: PLC0415

    # The client takes plain mappings for its input classes.
    client: Any = b

    registry = client_registry.build_client_registry(
        settings.clients,
        strategy=settings.strategy,
        request_timeout_ms=settings.retry.request_timeout_ms,
    )
    answers: dict[UUID, list[int]] = {}
    failed = 0
    last_error: Exception | None = None
    limit = asyncio.Semaphore(concurrency)

    async def ask(batch: Sequence[QuestionView]) -> None:
        nonlocal failed, last_error
        inputs = [
            {"question_id": str(question.entity_id), **view} for question, view in batch
        ]
        labels = [str(view["type"]) for _, view in batch]
        async with limit:
            with get_tracer(tracer).start_as_current_span(
                "agrag.resolution.ask",
                attributes={"agrag.question_count": len(batch)},
            ):
                try:
                    replies = await call_with_retry(
                        lambda options: client.SelectSameEntities(
                            inputs, schema.type_descriptions(labels), options
                        ),
                        settings.retry,
                        options={"client_registry": registry},
                        tracer=tracer,
                        function="SelectSameEntities",
                    )
                except Exception as exc:  # noqa: BLE001
                    record_swallowed_exception(exc)
                    failed += 1
                    last_error = exc
                    return
        sizes = {
            str(question.entity_id): len(question.candidates) for question, _ in batch
        }
        for reply in replies:
            size = sizes.get(reply.question_id)
            if size is not None and all(1 <= item <= size for item in reply.same):
                answers[UUID(reply.question_id)] = sorted(set(reply.same))

    await asyncio.gather(
        *(
            ask(views[start : start + QUESTIONS_PER_CALL])
            for start in range(0, len(views), QUESTIONS_PER_CALL)
        )
    )
    if failed:
        logger.warning(
            "Failed match question requests to the LLM: %d. Questions left pending: "
            "%d. Run consolidate(apply=True) to ask again. Last error: %s: %s",
            failed,
            len(views) - len(answers),
            type(last_error).__name__,
            last_error,
        )
    return answers, failed


async def ask_sort_mentions(
    items: Sequence[PendingItem],
    *,
    rules: str,
    refusals: Mapping[str, str],
    tracer: Tracer | None = None,
) -> tuple[dict[str, dict[str, object]], dict[str, Exception]]:
    """Ask the configured server LLM to sort the mentions of each name question.

    Args:
        items: Questions as a client gets them, each with its item id.
        rules: The sorting rules, shared with the client instructions.
        refusals: The reason each item's earlier answer was refused, by item id.
        tracer: Traces the call.

    Returns:
        The answer of each item the reply covers, as ``groups`` and ``uncertain``,
        and the error of the call when it failed. Without LLM settings nothing is
        asked.
    """
    settings = load_extraction_llm_settings()
    if settings is None:
        return {}, {}
    from agrag.llm import client_registry  # noqa: PLC0415
    from agrag.llm.baml_client import b  # noqa: PLC0415

    # The client takes plain mappings for its input classes.
    client: Any = b

    registry = client_registry.build_client_registry(
        settings.clients,
        strategy=settings.strategy,
        request_timeout_ms=settings.retry.request_timeout_ms,
    )
    questions = [
        {
            **item["input"],
            "item_id": item["item_id"],
            "refusal": refusals.get(item["item_id"]),
        }
        for item in items
    ]
    with get_tracer(tracer).start_as_current_span(
        "agrag.resolution.sort_mentions",
        attributes={"agrag.question_count": len(items)},
    ):
        try:
            replies = await call_with_retry(
                lambda options: client.SortMentions(rules, questions, options),
                settings.retry,
                options={"client_registry": registry},
                tracer=tracer,
                function="SortMentions",
            )
        except Exception as exc:  # noqa: BLE001
            record_swallowed_exception(exc)
            return {}, {item["item_id"]: exc for item in items}
    answers = {
        reply.item_id: {"groups": reply.groups, "uncertain": reply.uncertain}
        for reply in replies
    }
    return answers, {}


def question_rows(
    view: QuestionView, chosen: Sequence[int] | None, *, recheck: bool = False
) -> list[dict[str, object]]:
    """Return the rows that store one question.

    Args:
        view: The question and its input.
        chosen: The chosen list numbers, or None while the question is pending.
        recheck: Whether the question re-evaluates pairs that are already joined.
    """
    question, shown = view
    version = content_version(shown) if chosen is not None else None
    created_at = datetime.now(UTC).isoformat()
    return [
        {
            "id": str(match_pair_id(question.entity_id, item.entity_id)),
            "entity_id": str(question.entity_id),
            "candidate_id": str(item.entity_id),
            "state": "pending" if chosen is None else "answered",
            "similarity": item.similarity,
            "verdict": None
            if chosen is None
            else ("match" if number in chosen else "no_match"),
            "number": number,
            "content_version": version,
            "recheck": recheck,
            "created_at": created_at,
        }
        for number, item in enumerate(question.candidates, 1)
    ]


async def save_questions(
    graph_store: GraphStore | GraphStoreTransaction,
    rows: Sequence[dict[str, object]],
) -> None:
    """Replace the stored edges of the rows' pairs."""
    if not rows:
        return
    await graph_store.execute_write(
        delete_match_questions_query(), {"ids": [row["id"] for row in rows]}
    )
    await graph_store.execute_write(write_match_questions_query(), {"rows": list(rows)})
