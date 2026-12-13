"""Show match questions, ask a server LLM, and store what was asked."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.match_question import MatchQuestion, match_pair_id
from agrag.common.fingerprint import fingerprint_of
from agrag.common.text import normalize_text
from agrag.cypher.match_questions import (
    delete_match_questions_query,
    entity_passages_query,
    write_match_questions_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.extract import load_extraction_llm_settings
from agrag.llm.retry import call_with_retry
from agrag.observability import get_tracer, record_swallowed_exception


logger = logging.getLogger(__name__)

QUESTIONS_PER_CALL = 20
DEFAULT_LLM_CONCURRENCY = 2
_PASSAGE_CHARS = 300

QuestionView = tuple[MatchQuestion, dict[str, object]]
"""A question with the candidates that still exist, and the input shown for it."""


def content_version(view: dict[str, object]) -> str:
    """Return the version of a question's input, which covers all that is shown."""
    return fingerprint_of(view)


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
    groups = await read_entity_groups(graph_store, ids)
    rows = await graph_store.execute_read(
        entity_passages_query(), {"ids": [str(item) for item in ids]}
    )
    texts: dict[str, str] = {}
    for row in rows:
        texts.setdefault(str(row["entity_id"]), str(row["text"] or ""))

    def card(number: int, entity: Entity) -> dict[str, object]:
        group = groups.get(entity.id)
        names = [member.name for member in group.members] if group else []
        return {
            "number": number,
            "name": entity.name,
            "other_names": sorted(set(names) - {entity.name}),
            "description": str(entity.properties.get("description") or ""),
            "passage": _passage(texts.get(str(entity.id), ""), entity.name),
        }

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
                    "entity": card(0, entity),
                    "candidates": [
                        card(number, entities[item.entity_id])
                        for number, item in enumerate(candidates, 1)
                    ],
                },
            )
        )
    return views


def _passage(text: str, name: str) -> str:
    """Return about 300 characters of text around the first mention of a name."""
    found = normalize_text(text).find(normalize_text(name))
    position = max(0, text.lower().find(name.lower()) if found >= 0 else 0)
    start = max(0, position - _PASSAGE_CHARS // 2)
    return text[start : start + _PASSAGE_CHARS]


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


def question_rows(
    view: QuestionView, chosen: Sequence[int] | None
) -> list[dict[str, object]]:
    """Return the rows that store one question.

    Args:
        view: The question and its input.
        chosen: The chosen list numbers, or None while the question is pending.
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
