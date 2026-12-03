"""Maintenance of persisted entity matches: consolidate, reevaluate, deactivate.

These calls rewrite MATCHES edges and the resolved entities derived from
them, outside any Cutover Job.
"""

from collections.abc import Sequence
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.common.data_models.client_enrichment import UnverifiedPair
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.resolved_entity import BlockSource, ResolvedEntity
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.text import normalize_text
from agrag.cypher.entities import fetch_all_by_label_query
from agrag.cypher.resolution_read import fetch_active_matches_among_ids_query
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.graphdb.serialize import parse_entity_node
from agrag.ingestion.client_work.matches import store_unverified_matches
from agrag.ingestion.match_blocks import write_model_blocks
from agrag.ingestion.reports import ConsolidationReport, ReevaluationReport
from agrag.ingestion.resolve import resolve_among, resolve_created, resolve_persisted
from agrag.ingestion.resolve.zone_classifier import DEFAULT_LLM_CONCURRENCY
from agrag.ingestion.resolved_embeddings import embed_resolved_entities
from agrag.ingestion.resolved_entities import (
    MatchComponent,
    MatchDecision,
    deactivate_match_and_rebuild,
    match_decision_components,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.ingestion.vector_sync import VectorSync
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
    no_match_pairs: Sequence[tuple[UUID, UUID]] = (),
    llm_enabled: bool = True,
) -> tuple[list[ResolvedEntity], list[StageFailure], int]:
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
        no_match_pairs: Fresh explicit rejections to record as model blocks.
        llm_enabled: Whether a model may summarize conflicting descriptions.

    Returns:
        The rebuilt resolved entities, the recorded failures, and the number
        of match decisions the admission check refused.
    """
    with tracer.start_as_current_span(
        "agrag.merge.rebuild_components",
        attributes={"agrag.component_count": len(components)},
    ):
        if no_match_pairs and not components:
            await write_model_blocks(graph_store, no_match_pairs)
        failures: list[StageFailure] = []
        rebuilt: list[ResolvedEntity] = []
        refused_count = 0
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
                        tracer=tracer,
                        vector_sync=vector_sync,
                        model_blocks=no_match_pairs,
                        llm_enabled=llm_enabled,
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
            refused_count += len(rebuild.refused_decisions)
        failures.extend(
            await embed_resolved_entities(
                rebuilt,
                embedder=embedder,
                graph_store=graph_store,
                error_policy=error_policy,
                vector_sync=vector_sync,
            )
        )
        return rebuilt, failures, refused_count


async def deactivate_match(
    match_id: UUID,
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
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
            tracer=tracer,
            vector_sync=vector_sync,
            block_source=BlockSource.USER,
            llm_enabled=llm_enabled,
        )
        await embed_resolved_entities(
            result.resolved_entities,
            embedder=embedder,
            graph_store=graph_store,
            error_policy=ErrorPolicy.RAISE,
            vector_sync=vector_sync,
        )
        return result.resolved_entities


async def reconcile_created_entities(
    created_entity_ids: list[UUID],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    max_llm_pairs: int,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> list[StageFailure]:
    """Resolve entities a committed job created against everything committed.

    A job resolves its mentions against committed data only, so an entity
    that a concurrent job created and had not committed yet is never a
    candidate. Running this after the commit closes that gap: the matches are
    written and the resolved entities rebuilt the way ``consolidate`` does.
    A failure is returned, never raised, because the job already committed.

    Args:
        created_entity_ids: The entities the job created.
        schema: The graph schema.
        graph_store: The store the job committed to.
        embedder: Embeds entity names and rebuilt resolved entities.
        tracer: A tracer to record spans.
        max_llm_pairs: The most ambiguous pairs per label sent to the LLM.
        llm_concurrency: Maximum concurrent LLM verification requests.
        vector_store: External vector index for resolution candidates, or None.
        vector_sync: Uses the configured external vector store when set.
        llm_enabled: Whether a model may summarize conflicting descriptions.

    Returns:
        The recorded failures.
    """
    if not created_entity_ids:
        return []
    with tracer.start_as_current_span(
        "agrag.ingestion.reconcile_created_entities",
        attributes={"agrag.created_entity_count": len(created_entity_ids)},
    ):
        try:
            loaded = await load_entities(graph_store, created_entity_ids, tracer=tracer)
            created = [loaded[i] for i in created_entity_ids if i in loaded]
            if not created:
                return []
            pool, result, failures = await resolve_created(
                created,
                graph_store=graph_store,
                embedder=embedder,
                vector_store=vector_store,
                entity_labels=[entity.label for entity in schema.entities],
                schema=schema,
                tracer=tracer,
                max_llm_pairs=max_llm_pairs,
                llm_concurrency=llm_concurrency,
                error_policy=ErrorPolicy.SKIP,
                llm_enabled=llm_enabled,
            )
            decisions = [
                MatchDecision(
                    entity_a_id=pool[match.left_index].id,
                    entity_b_id=pool[match.right_index].id,
                    comparator=match.comparator,
                    score=match.score,
                    reasoning=match.reasoning,
                    decided_at=match.decided_at,
                    similarity=match.similarity,
                    batch_id=match.batch_id,
                )
                for match in result.matches
            ]
            no_match_pairs = [
                (pool[left].id, pool[right].id)
                for left, right in result.no_match_pairs
                if left < len(pool) and right < len(pool)
            ]
            members_by_id = {entity.id: entity for entity in pool}
            components: list[MatchComponent] = []
            for component in match_decision_components(decisions):
                member_ids = {d.entity_a_id for d in component} | {
                    d.entity_b_id for d in component
                }
                components.append(
                    (component, [members_by_id[member_id] for member_id in member_ids])
                )
            _, rebuild_failures, _ = await write_and_rebuild_components(
                components,
                schema=schema,
                graph_store=graph_store,
                embedder=embedder,
                tracer=tracer,
                error_policy=ErrorPolicy.SKIP,
                vector_sync=vector_sync,
                no_match_pairs=no_match_pairs,
                llm_enabled=llm_enabled,
            )
        except Exception as exc:  # noqa: BLE001
            trace_id, span_id = record_stage_failure(exc)
            return [
                StageFailure(
                    item_id=",".join(
                        str(entity_id) for entity_id in created_entity_ids
                    ),
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    trace_id=trace_id,
                    span_id=span_id,
                )
            ]
        return [*failures, *rebuild_failures]


async def consolidate(
    *,
    apply: bool,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    max_llm_pairs: int,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> ConsolidationReport:
    """Run resolution against every persisted entity. See ``Graph.consolidate``."""
    with tracer.start_as_current_span("agrag.ingestion.consolidate"):
        would_match: list[MatchDecision] = []
        no_match_pairs: list[tuple[UUID, UUID]] = []
        ambiguous_count = 0
        failed_llm_requests = 0
        cap_truncated_pairs = 0
        llm_unavailable_pairs = 0
        entities_by_id: dict[UUID, Entity] = {}
        undecided_pairs: list[UnverifiedPair] = []
        candidate_read_failures: list[StageFailure] = []
        # For each label, fetch all entities, then pairwise compare via Resolver
        for entity_type in schema.entities:
            label = entity_type.label
            all_entities = await all_entities_by_label(graph_store, label)
            if len(all_entities) < 2:
                continue
            resolution_result, candidate_failures = await resolve_persisted(
                all_entities,
                graph_store=graph_store,
                embedder=embedder,
                vector_store=vector_store,
                entity_labels=[entity.label for entity in schema.entities],
                schema=schema,
                tracer=tracer,
                max_llm_pairs=max_llm_pairs,
                llm_concurrency=llm_concurrency,
                error_policy=ErrorPolicy.SKIP,
                llm_enabled=llm_enabled,
            )
            candidate_read_failures.extend(candidate_failures)
            ambiguous_count += resolution_result.ambiguous_count
            failed_llm_requests += resolution_result.failed_llm_requests
            cap_truncated_pairs += resolution_result.cap_truncated_pairs
            llm_unavailable_pairs += resolution_result.llm_unavailable_pairs
            entities_by_id.update({entity.id: entity for entity in all_entities})
            no_match_pairs.extend(
                (all_entities[left].id, all_entities[right].id)
                for left, right in resolution_result.no_match_pairs
                if left < len(all_entities) and right < len(all_entities)
            )
            if not llm_enabled:
                undecided_pairs.extend(
                    UnverifiedPair(
                        entity_a_id=all_entities[left].id,
                        entity_b_id=all_entities[right].id,
                        similarity=0.0,
                    )
                    for left, right in resolution_result.unresolved_pairs
                    if left < len(all_entities) and right < len(all_entities)
                )
            for match in resolution_result.matches:
                would_match.append(
                    MatchDecision(
                        entity_a_id=all_entities[match.left_index].id,
                        entity_b_id=all_entities[match.right_index].id,
                        comparator=match.comparator,
                        score=match.score,
                        reasoning=match.reasoning,
                        decided_at=match.decided_at,
                        similarity=match.similarity,
                        batch_id=match.batch_id,
                    )
                )

        consolidation_failures: list[StageFailure] = list(candidate_read_failures)
        rebuilt_entities: list[ResolvedEntity] = []
        refused_matches = 0
        if apply:
            components: list[MatchComponent] = []
            for decisions in match_decision_components(would_match):
                member_ids = {decision.entity_a_id for decision in decisions} | {
                    decision.entity_b_id for decision in decisions
                }
                components.append(
                    (
                        decisions,
                        [entities_by_id[member_id] for member_id in member_ids],
                    )
                )
            (
                rebuilt_entities,
                rebuild_failures,
                refused_matches,
            ) = await write_and_rebuild_components(
                components,
                schema=schema,
                graph_store=graph_store,
                embedder=embedder,
                tracer=tracer,
                error_policy=ErrorPolicy.SKIP,
                vector_sync=vector_sync,
                no_match_pairs=no_match_pairs,
                llm_enabled=llm_enabled,
            )
            consolidation_failures.extend(rebuild_failures)
            if not llm_enabled:
                await store_unverified_matches(
                    graph_store,
                    undecided_pairs,
                    reopen_uncertain=True,
                )

        return ConsolidationReport(
            would_match=would_match,
            applied=apply and bool(rebuilt_entities),
            failures=consolidation_failures,
            ambiguous_count=ambiguous_count,
            failed_llm_requests=failed_llm_requests,
            cap_truncated_pairs=cap_truncated_pairs,
            llm_unavailable_pairs=llm_unavailable_pairs,
            refused_matches=refused_matches,
        )


async def reevaluate(  # noqa: PLR0915
    entity_ids: list[UUID],
    *,
    schema: GraphSchema,
    graph_store: GraphStore,
    embedder: Embedder,
    tracer: Tracer,
    max_llm_pairs: int,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> ReevaluationReport:
    """Reevaluate matches among the given entities. See ``Graph.reevaluate``."""
    with tracer.start_as_current_span(
        "agrag.ingestion.reevaluate",
        attributes={"agrag.entity_count": len(entity_ids)},
    ):
        unique_ids = list(dict.fromkeys(entity_ids))
        if not unique_ids:
            return ReevaluationReport()
        entities_by_id = {
            entity.id: entity
            for entity in await load_input_entities(
                graph_store, unique_ids, tracer=tracer
            )
        }
        entities = [entities_by_id[e] for e in unique_ids]
        resolution = await resolve_among(
            entities,
            embedder=embedder,
            tracer=tracer,
            max_llm_pairs=max_llm_pairs,
            schema=schema,
            llm_concurrency=llm_concurrency,
            graph_store=graph_store,
            llm_enabled=llm_enabled,
        )
        no_match_pairs = [
            (unique_ids[left], unique_ids[right])
            for left, right in resolution.no_match_pairs
            if left < len(unique_ids) and right < len(unique_ids)
        ]
        confirmed = {
            frozenset((unique_ids[m.left_index], unique_ids[m.right_index])): m
            for m in resolution.matches
        }
        exact_pairs = {
            frozenset((unique_ids[left], unique_ids[right]))
            for left in range(len(entities))
            for right in range(left + 1, len(entities))
            if normalize_text(entities[left].name)
            == normalize_text(entities[right].name)
        }
        # An undecided pair has no rejection verdict, so keep its committed edge.
        unresolved = {
            frozenset((unique_ids[left], unique_ids[right]))
            for left, right in resolution.unresolved_pairs
        }
        if not llm_enabled:
            await store_unverified_matches(
                graph_store,
                [
                    UnverifiedPair(
                        entity_a_id=unique_ids[left],
                        entity_b_id=unique_ids[right],
                        similarity=0.0,
                    )
                    for left, right in resolution.unresolved_pairs
                    if left < len(unique_ids) and right < len(unique_ids)
                ],
                reopen_uncertain=True,
            )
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
        decisions = sorted(
            (
                MatchDecision(
                    entity_a_id=first,
                    entity_b_id=second,
                    comparator=match.comparator,
                    score=match.score,
                    reasoning=match.reasoning,
                    decided_at=match.decided_at,
                    similarity=match.similarity,
                    batch_id=match.batch_id,
                )
                for pair, match in confirmed.items()
                if pair not in active
                for first, second in (sorted(pair, key=str),)
            ),
            key=lambda d: str(match_id_for(d.entity_a_id, d.entity_b_id)),
        )
        if no_match_pairs and not decisions:
            await write_model_blocks(graph_store, no_match_pairs)
        rebuilt: list[ResolvedEntity] = []
        matches_added: list[MatchDecision] = []
        refused_matches = 0
        for component in match_decision_components(decisions):
            member_ids = {d.entity_a_id for d in component} | {
                d.entity_b_id for d in component
            }
            with tracer.start_as_current_span(
                "agrag.merge.rebuild_component",
                attributes={"agrag.member_count": len(member_ids)},
            ):
                rebuild = await write_matches_and_rebuild(
                    component,
                    graph_store=graph_store,
                    schema=schema,
                    members=[entities_by_id[m] for m in member_ids],
                    tracer=tracer,
                    vector_sync=vector_sync,
                    model_blocks=no_match_pairs,
                    llm_enabled=llm_enabled,
                )
            rebuilt.extend(rebuild.resolved_entities)
            refused_matches += len(rebuild.refused_decisions)
            refused_pairs = {
                frozenset((decision.entity_a_id, decision.entity_b_id))
                for decision in rebuild.refused_decisions
            }
            matches_added.extend(
                decision
                for decision in component
                if frozenset((decision.entity_a_id, decision.entity_b_id))
                not in refused_pairs
            )
        matches_removed: list[UUID] = []
        matches_unverified: list[UUID] = []
        removed_pairs: set[frozenset[UUID]] = set()
        for pair, match_id in sorted(active.items(), key=lambda item: str(item[1])):
            if pair in confirmed or pair in exact_pairs:
                continue
            if pair in unresolved:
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
                    tracer=tracer,
                    vector_sync=vector_sync,
                    llm_enabled=llm_enabled,
                )
            rebuilt.extend(deactivation.resolved_entities)
            matches_removed.append(match_id)
            removed_pairs.add(pair)
        await embed_resolved_entities(
            rebuilt,
            embedder=embedder,
            graph_store=graph_store,
            error_policy=ErrorPolicy.SKIP,
            vector_sync=vector_sync,
        )
        touched = {e for d in matches_added for e in (d.entity_a_id, d.entity_b_id)}
        touched |= {e for pair in removed_pairs for e in pair}
        return ReevaluationReport(
            entities_reevaluated=unique_ids,
            matches_added=matches_added,
            matches_removed=matches_removed,
            matches_unverified=matches_unverified,
            failed_llm_requests=resolution.failed_llm_requests,
            cap_truncated_pairs=resolution.cap_truncated_pairs,
            llm_unavailable_pairs=resolution.llm_unavailable_pairs,
            unchanged_count=sum(1 for e in unique_ids if e not in touched),
            refused_matches=refused_matches,
        )
