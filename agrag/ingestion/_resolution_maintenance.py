"""Maintenance of persisted entity matches: consolidate, reevaluate, deactivate.

These calls rewrite MATCHES edges and the resolved entities derived from
them, outside any Cutover Job.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.resolved_entity import BlockSource, ResolvedEntity
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.text import normalize_text
from agrag.cypher.entities import fetch_all_by_label_query
from agrag.cypher.match_questions import (
    entity_documents_query,
    mark_searched_query,
    unsearched_mentions_query,
)
from agrag.cypher.resolution_read import (
    fetch_active_matches_among_ids_query,
    load_failed_resolved_entities_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.graphdb.serialize import parse_entity_node
from agrag.ingestion.match_questions import (
    DEFAULT_LLM_CONCURRENCY,
    ask_llm,
    question_rows,
    save_questions,
    view_questions,
)
from agrag.ingestion.name_groups import (
    close_settled_pairs,
    open_name_questions,
    waiting_documents,
)
from agrag.ingestion.reports import ConsolidationReport, ReevaluationReport
from agrag.ingestion.resolve.shortlist import build_short_lists
from agrag.ingestion.resolved_embeddings import embed_resolved_entities
from agrag.ingestion.resolved_entities import (
    MatchComponent,
    MatchDecision,
    deactivate_match_and_rebuild,
    match_decision_components,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.ingestion.vector_sync import VectorSync, parse_resolved_entity
from agrag.loaders.types import ErrorPolicy
from agrag.observability import record_stage_failure
from agrag.vectordb.base import VectorStore


async def all_entities_by_label(graph_store: GraphStore, label: str) -> list[Entity]:
    """Return every persisted entity with label, for consolidate().

    Plain pagination through GraphStore.

    Args:
        graph_store: The store to read from.
        label: The entity label to fetch.

    Returns:
        All entities with that label.
    """
    entities: list[Entity] = []
    skip = 0
    limit = 256
    while True:
        query = fetch_all_by_label_query(label)
        rows = await graph_store.execute_read(query, {"skip": skip, "limit": limit})
        if not rows:
            break
        for row in rows:
            entity = parse_entity_node(row.get("n"))
            if entity is not None:
                entities.append(entity)
        if len(rows) < limit:
            break
        skip += limit
    return entities


async def load_input_entities(
    graph_store: GraphStore, unique_ids: list[UUID], *, tracer: Tracer
) -> list[Entity]:
    """Fetch live entities for the given ids, preserving input order.

    Args:
        graph_store: The store to read from.
        unique_ids: Deduped entity ids to fetch.
        tracer: A tracer to record spans.

    Returns:
        The live entities in input order.

    Raises:
        ValueError: An id has no live persisted entity.
    """
    entities_by_id = await load_entities(graph_store, unique_ids, tracer=tracer)
    missing = [e for e in unique_ids if e not in entities_by_id]
    if missing:
        raise ValueError("Unknown entity ids: " + ", ".join(str(m) for m in missing))
    return [entities_by_id[e] for e in unique_ids]


async def write_and_rebuild_components(
    components: list[MatchComponent],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    error_policy: ErrorPolicy,
    vector_sync: VectorSync | None = None,
) -> tuple[list[ResolvedEntity], list[StageFailure], list[MatchDecision]]:
    """Rebuild committed match components and embed the resolved entities.

    Runs outside any Cutover Job, so each write replaces the previous
    rebuild of the components it grows or merges, including its
    ``RESOLVED_AS`` edges. The rebuilt resolved entities are then embedded.

    Args:
        components: The match decisions and raw members of each
            component to rebuild.
        schema: The graph schema.
        graph_store: The store the matches live in.
        embedder: Embeds rebuilt resolved entities.
        tracer: A tracer to record spans.
        error_policy: RAISE propagates the first failure; any other
            policy records it and continues.
        vector_sync: Mirrors rebuilt resolved-entity vectors when set.

    Returns:
        The rebuilt resolved entities, the recorded failures, and the match
        decisions the admission check refused.
    """
    with tracer.start_as_current_span(
        "agrag.merge.rebuild_components",
        attributes={"agrag.component_count": len(components)},
    ):
        failures: list[StageFailure] = []
        rebuilt: list[ResolvedEntity] = []
        refused: list[MatchDecision] = []
        for decisions, members in components:
            with tracer.start_as_current_span(
                "agrag.merge.rebuild_component",
                attributes={"agrag.member_count": len(members)},
            ):
                try:
                    rebuild = await write_matches_and_rebuild(
                        decisions,
                        graph_store=graph_store,
                        schema=schema,
                        members=members,
                        vector_sync=vector_sync,
                    )
                except Exception as exc:  # noqa: BLE001
                    if error_policy is ErrorPolicy.RAISE:
                        raise
                    trace_id, span_id = record_stage_failure(exc)
                    failures.append(
                        StageFailure(
                            item_id=",".join(str(member.id) for member in members),
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                            trace_id=trace_id,
                            span_id=span_id,
                        )
                    )
                    continue
            rebuilt.extend(rebuild.resolved_entities)
            refused.extend(rebuild.refused_decisions)
        failures.extend(
            await embed_resolved_entities(
                rebuilt,
                embedder=embedder,
                graph_store=graph_store,
                error_policy=error_policy,
                vector_sync=vector_sync,
            )
        )
        return rebuilt, failures, refused


async def deactivate_match(
    match_id: UUID,
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    vector_sync: VectorSync | None = None,
) -> list[ResolvedEntity]:
    """Deactivate a semantic match and embed the replacement resolved entities."""
    with tracer.start_as_current_span(
        "agrag.ingestion.deactivate_match",
        attributes={"agrag.match_id": str(match_id)},
    ):
        result = await deactivate_match_and_rebuild(
            match_id,
            graph_store=graph_store,
            schema=schema,
            vector_sync=vector_sync,
            block_source=BlockSource.USER,
        )
        await embed_resolved_entities(
            result.resolved_entities,
            embedder=embedder,
            graph_store=graph_store,
            error_policy=ErrorPolicy.RAISE,
            vector_sync=vector_sync,
        )
        return result.resolved_entities


@dataclass
class QuestionRun:
    """What one round of questions did.

    Attributes:
        matches: The pairs the server LLM chose.
        pending_pairs: Listed pairs that have no answer yet.
        unsearched: Entities whose short list could not be built.
        asked: Questions built.
        answered: Questions the server LLM answered.
        failed_requests: Server LLM calls that failed.
        refused: Matches the admission check refused.
        applied: Whether any resolved entity was written for the matches.
        failures: Search and write failures.
        rows: The stored form of the questions.
    """

    matches: list[MatchDecision] = field(default_factory=list)
    pending_pairs: set[frozenset[UUID]] = field(default_factory=set)
    unsearched: set[UUID] = field(default_factory=set)
    asked: int = 0
    answered: int = 0
    failed_requests: int = 0
    refused: list[MatchDecision] = field(default_factory=list)
    applied: bool = False
    failures: list[StageFailure] = field(default_factory=list)
    rows: list[dict[str, object]] = field(default_factory=list)


async def ask_about_entities(
    entities: list[Entity],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
    pool: list[Entity] | None = None,
    apply: bool = True,
    waiting: Collection[str] = (),
) -> QuestionRun:
    """Ask which similar entities are the same thing as each entity.

    A server LLM with ``llm_enabled`` answers right away. A question without an
    answer is stored as pending, for a client or for the server's sorting.

    Args:
        entities: The entities that ask.
        schema: The graph schema.
        graph_store: The store the entities live in.
        embedder: Embeds names and rebuilt resolved entities.
        tracer: A tracer to record spans.
        llm_concurrency: Maximum server LLM calls at a time.
        vector_store: External vector index for candidates, or None.
        vector_sync: Mirrors rebuilt resolved-entity vectors when set.
        llm_enabled: Whether a server LLM may be called.
        pool: When set, candidates come only from these entities.
        apply: Whether to write the matches and the questions.
        waiting: Keys of documents whose mentions are left out of the search.

    Returns:
        The matches, the unanswered pairs and the counts.
    """
    lists = await build_short_lists(
        entities,
        graph_store=graph_store,
        embedder=embedder,
        vector_store=vector_store,
        pool=pool,
        waiting=waiting,
    )
    views = await view_questions(graph_store, lists.questions, schema=schema)
    answers, failed_requests = (
        await ask_llm(views, schema=schema, concurrency=llm_concurrency, tracer=tracer)
        if llm_enabled
        else ({}, 0)
    )
    run = QuestionRun(
        unsearched={UUID(failure.item_id) for failure in lists.failures},
        asked=len(views),
        answered=len(answers),
        failed_requests=failed_requests,
        failures=list(lists.failures),
        rows=[
            row
            for view in views
            for row in question_rows(
                view, answers.get(view[0].entity_id), recheck=pool is not None
            )
        ],
    )
    for question, _ in views:
        chosen = answers.get(question.entity_id)
        for number, candidate in enumerate(question.candidates, 1):
            if chosen is None:
                run.pending_pairs.add(
                    frozenset((question.entity_id, candidate.entity_id))
                )
            elif number in chosen:
                run.matches.append(
                    MatchDecision(
                        entity_a_id=question.entity_id,
                        entity_b_id=candidate.entity_id,
                        comparator="llm",
                        similarity=candidate.similarity,
                        decided_at=datetime.now(UTC),
                    )
                )
    if not apply:
        return run
    rebuilt, write_failures, run.refused = await write_matches(
        run.matches,
        schema=schema,
        graph_store=graph_store,
        embedder=embedder,
        tracer=tracer,
        vector_sync=vector_sync,
    )
    run.applied = bool(rebuilt)
    run.failures.extend(write_failures)
    # A match that was not written is not stored as answered, so consolidate
    # asks about its pair again.
    unwritten = [set(failure.item_id.split(",")) for failure in write_failures]
    rows = [
        row
        for row in run.rows
        if row["verdict"] != "match"
        or not any(
            {row["entity_id"], row["candidate_id"]} <= members for members in unwritten
        )
    ]
    await graph_store.run_in_transaction(
        lambda transaction: save_questions(transaction, rows)
    )
    return run


async def write_matches(
    decisions: list[MatchDecision],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    vector_sync: VectorSync | None = None,
    error_policy: ErrorPolicy = ErrorPolicy.SKIP,
) -> tuple[list[ResolvedEntity], list[StageFailure], list[MatchDecision]]:
    """Write match decisions, one component at a time.

    Returns:
        The rebuilt resolved entities, the failures and the refused decisions.
    """
    if not decisions:
        return [], [], []
    loaded = await load_entities(
        graph_store,
        [e for d in decisions for e in (d.entity_a_id, d.entity_b_id)],
        tracer=tracer,
    )
    components: list[MatchComponent] = []
    for component in match_decision_components(decisions):
        member_ids = {d.entity_a_id for d in component} | {
            d.entity_b_id for d in component
        }
        components.append((component, [loaded[i] for i in member_ids if i in loaded]))
    return await write_and_rebuild_components(
        components,
        schema=schema,
        graph_store=graph_store,
        embedder=embedder,
        tracer=tracer,
        error_policy=error_policy,
        vector_sync=vector_sync,
    )


async def advance_matching(
    touched_entity_ids: list[UUID],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool,
) -> list[StageFailure]:
    """Ask the questions that can be asked now. Safe to repeat.

    Nothing is asked while a document of the touched entities still waits for
    extraction. Questions about equal names come first, then questions about
    similar names, and the similar names wait until no name is open. A client
    answers the open questions. A failure is returned, never raised, because the job
    already committed.

    Args:
        touched_entity_ids: Entities that a committed job created or changed.
        schema: The graph schema.
        graph_store: The store the job committed to.
        embedder: Embeds entity names and rebuilt resolved entities.
        tracer: A tracer to record spans.
        llm_concurrency: Maximum server LLM calls at a time.
        vector_store: External vector index for candidates, or None.
        vector_sync: Uses the configured external vector store when set.
        llm_enabled: Unused until the server's LLM answers name questions.

    Returns:
        The recorded failures.
    """
    with tracer.start_as_current_span(
        "agrag.ingestion.advance_matching",
        attributes={"agrag.touched_entity_count": len(touched_entity_ids)},
    ):
        try:
            waiting = await waiting_documents(graph_store)
            if touched_entity_ids:
                rows = await graph_store.execute_read(
                    entity_documents_query(),
                    {"ids": [str(item) for item in touched_entity_ids]},
                )
                documents = {str(row["document_key"]) for row in rows}
                if documents and documents <= waiting:
                    return []
            await close_settled_pairs(graph_store)
            failures: list[StageFailure] = []
            if await open_name_questions(graph_store, waiting=waiting):
                return failures
            rows = await graph_store.execute_read(
                unsearched_mentions_query(), {"waiting": sorted(waiting)}
            )
            name_of = {
                UUID(str(row["entity_id"])): str(row["name_key"]) for row in rows
            }
            groups = await read_entity_groups(graph_store, list(name_of))
            # One member asks for each name of a group. Its search covers the new
            # members of the group that carry the same name, and no others.
            covered: dict[tuple[UUID, str], list[UUID]] = {}
            for entity_id, key in name_of.items():
                group = groups.get(entity_id)
                covered.setdefault(
                    (group.shown_id if group else entity_id, key), []
                ).append(entity_id)
            askers = [members[0] for members in covered.values()]
            marked: list[UUID] = []
            if askers:
                loaded = await load_entities(graph_store, askers, tracer=tracer)
                run = await ask_about_entities(
                    [loaded[item] for item in askers if item in loaded],
                    schema=schema,
                    graph_store=graph_store,
                    embedder=embedder,
                    tracer=tracer,
                    llm_concurrency=llm_concurrency,
                    vector_store=vector_store,
                    vector_sync=vector_sync,
                    llm_enabled=False,
                    waiting=waiting,
                )
                failures.extend(run.failures)
                marked = [
                    member
                    for members in covered.values()
                    if members[0] in loaded and members[0] not in run.unsearched
                    for member in members
                ]
            if marked:
                await graph_store.execute_write(
                    mark_searched_query(), {"ids": [str(item) for item in marked]}
                )
            return failures
        except Exception as exc:  # noqa: BLE001
            trace_id, span_id = record_stage_failure(exc)
            return [
                StageFailure(
                    item_id=",".join(str(item) for item in touched_entity_ids),
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    trace_id=trace_id,
                    span_id=span_id,
                )
            ]


async def consolidate(
    *,
    apply: bool,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> ConsolidationReport:
    """Ask about every persisted entity. See ``Graph.consolidate``."""
    with tracer.start_as_current_span("agrag.ingestion.consolidate"):
        every = [
            entity
            for entity_type in schema.entities
            for entity in await all_entities_by_label(graph_store, entity_type.label)
        ]
        groups = await read_entity_groups(graph_store, [entity.id for entity in every])
        shown = {group.shown_id for group in groups.values()}
        entities = [
            entity for entity in every if entity.id in shown or entity.id not in groups
        ]
        run = await ask_about_entities(
            entities,
            schema=schema,
            graph_store=graph_store,
            embedder=embedder,
            tracer=tracer,
            llm_concurrency=llm_concurrency,
            vector_store=vector_store,
            vector_sync=vector_sync,
            llm_enabled=False,
            apply=apply,
        )
        # A group whose embedding failed gets its embedding again.
        retry_failures: list[StageFailure] = []
        if apply:
            rows = await graph_store.execute_read(
                load_failed_resolved_entities_query(), {}
            )
            retry_failures = await embed_resolved_entities(
                [
                    group
                    for row in rows
                    if (group := parse_resolved_entity(row.get("resolved"))) is not None
                ],
                embedder=embedder,
                graph_store=graph_store,
                error_policy=ErrorPolicy.SKIP,
                vector_sync=vector_sync,
            )
        return ConsolidationReport(
            would_match=run.matches,
            applied=run.applied,
            failures=[*retry_failures, *run.failures],
            questions_asked=run.asked,
            questions_answered=0,
            questions_pending=run.asked,
            refused_matches=len(run.refused),
        )


async def reevaluate(
    entity_ids: list[UUID],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> ReevaluationReport:
    """Ask again about the given entities. See ``Graph.reevaluate``."""
    with tracer.start_as_current_span(
        "agrag.ingestion.reevaluate",
        attributes={"agrag.entity_count": len(entity_ids)},
    ):
        unique_ids = list(dict.fromkeys(entity_ids))
        if not unique_ids:
            return ReevaluationReport()
        entities = await load_input_entities(graph_store, unique_ids, tracer=tracer)
        edge_rows = await graph_store.execute_read(
            fetch_active_matches_among_ids_query(),
            {"ids": [str(e) for e in unique_ids], "job_id": None},
        )
        active: dict[frozenset[UUID], UUID] = {}
        for row in edge_rows:
            if not isinstance(row, dict):
                continue
            try:
                pair = frozenset(
                    (UUID(str(row["entity_a_id"])), UUID(str(row["entity_b_id"])))
                )
                match_id = UUID(str(row["match_id"]))
            except (KeyError, TypeError, ValueError):
                continue
            if len(pair) == 2:
                active.setdefault(pair, match_id)
        run = await ask_about_entities(
            entities,
            schema=schema,
            graph_store=graph_store,
            embedder=embedder,
            tracer=tracer,
            llm_concurrency=llm_concurrency,
            vector_sync=vector_sync,
            llm_enabled=llm_enabled,
            pool=entities,
            apply=False,
        )
        confirmed = {frozenset((d.entity_a_id, d.entity_b_id)) for d in run.matches}
        decisions = sorted(
            (
                d
                for d in run.matches
                if frozenset((d.entity_a_id, d.entity_b_id)) not in active
            ),
            key=lambda d: str(match_id_for(d.entity_a_id, d.entity_b_id)),
        )
        rebuilt, _, refused = await write_matches(
            decisions,
            schema=schema,
            graph_store=graph_store,
            embedder=embedder,
            tracer=tracer,
            vector_sync=vector_sync,
            error_policy=ErrorPolicy.RAISE,
        )
        refused_pairs = {frozenset((d.entity_a_id, d.entity_b_id)) for d in refused}
        matches_added = [
            d
            for d in decisions
            if frozenset((d.entity_a_id, d.entity_b_id)) not in refused_pairs
        ]
        names = {e.id: normalize_text(e.name) for e in entities}
        matches_removed: list[UUID] = []
        matches_unverified: list[UUID] = []
        removed_pairs: set[frozenset[UUID]] = set()
        deactivated: list[ResolvedEntity] = []
        for pair, match_id in sorted(active.items(), key=lambda item: str(item[1])):
            if pair in confirmed or len({names[e] for e in pair}) == 1:
                continue
            # A pair with no answer has not been rejected, so it keeps its match.
            if pair in run.pending_pairs or pair & run.unsearched:
                matches_unverified.append(match_id)
                continue
            with tracer.start_as_current_span(
                "agrag.merge.deactivate_component",
                attributes={"agrag.match_id": str(match_id)},
            ):
                deactivation = await deactivate_match_and_rebuild(
                    match_id,
                    graph_store=graph_store,
                    schema=schema,
                    vector_sync=vector_sync,
                )
            deactivated.extend(deactivation.resolved_entities)
            matches_removed.append(match_id)
            removed_pairs.add(pair)
        await embed_resolved_entities(
            deactivated,
            embedder=embedder,
            graph_store=graph_store,
            error_policy=ErrorPolicy.SKIP,
            vector_sync=vector_sync,
        )
        await graph_store.run_in_transaction(
            lambda transaction: save_questions(transaction, run.rows)
        )
        touched = {e for d in matches_added for e in (d.entity_a_id, d.entity_b_id)}
        touched |= {e for pair in removed_pairs for e in pair}
        return ReevaluationReport(
            entities_reevaluated=unique_ids,
            matches_added=matches_added,
            matches_removed=matches_removed,
            matches_unverified=matches_unverified,
            questions_asked=run.asked,
            questions_answered=run.answered,
            questions_pending=run.asked - run.answered,
            failed_llm_requests=run.failed_requests,
            unchanged_count=sum(1 for e in unique_ids if e not in touched),
            refused_matches=len(refused),
        )
