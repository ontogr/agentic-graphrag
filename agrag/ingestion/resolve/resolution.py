"""Find the persisted raw entity of each mention, and group mentions by it.

Ingestion calls the functions here. Each mention is one name in one passage.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.common.data_models.claim import CLAIM_ABOUT, HAS_CLAIM
from agrag.common.data_models.community import MEMBER_OF
from agrag.common.data_models.entity import Entity, raw_entity_key
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_schema import UNVERIFIED_MATCH
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.structure import (
    HAS_ACTIVATION,
    HAS_CHILD,
    HAS_DOCUMENT,
    HAS_PART,
)
from agrag.cypher.entities import fetch_by_merge_keys_query
from agrag.graphdb.base import GraphStore
from agrag.graphdb.serialize import parse_entity_node
from agrag.ingestion.resolve.exact_groups import exact_resolution_groups
from agrag.ingestion.resolve.resolver import ResolutionGroup, ResolutionResult
from agrag.observability import get_tracer


# Relationship types Graph.open() always registers.
BUILTIN_RELATION_TYPES = [
    "MENTIONED_IN",
    MEMBER_OF,
    HAS_PART,
    "NEXT_CHUNK",
    HAS_CHILD,
    HAS_DOCUMENT,
    HAS_ACTIVATION,
    "MATCHES",
    "RESOLVED_AS",
    "KEEP_APART",
    HAS_CLAIM,
    CLAIM_ABOUT,
    UNVERIFIED_MATCH,
]


@dataclass
class BatchResolution:
    """The outcome of resolving one batch of mentions.

    Attributes:
        exact_matches: Mention index to the persisted entity it matches by
            merge key.
        groups: Mentions that share one raw entity.
        result: Always None: no resolver pass runs on write.
        persisted_ids: Always empty: no candidates are read on write.
        candidate_entities: Always empty: no candidates are read on write.
        failures: Always empty: no candidates are read on write.
        unresolved_indices: Always empty: no candidates are read on write.
    """

    exact_matches: dict[int, Entity]
    groups: list[ResolutionGroup]
    result: ResolutionResult | None
    persisted_ids: dict[int, UUID] = field(default_factory=dict)
    candidate_entities: dict[UUID, Entity] = field(default_factory=dict)
    failures: list[StageFailure] = field(default_factory=list)
    unresolved_indices: set[int] = field(default_factory=set)


async def find_exact_matches(
    mentions: list[ExtractedEntity],
    *,
    graph_store: GraphStore,
    job_id: UUID | str | None = None,
) -> dict[int, Entity]:
    """Return each mention index's matching persisted Entity, if it has one.

    One batched read per distinct label present in mentions. A row is
    mapped back to its mention(s) by the merge_key the row's alias was
    matched on -- returned alongside the node by fetch_by_merge_keys_query
    -- rather than by re-deriving a key from the resolved entity's current
    name: an accepted alias can name an entity by something other than its
    current canonical name (see upsert_merge_alias_query), so re-deriving
    would silently fail to map those mentions back. Rows without a returned
    merge_key (plain mocks) fall back to the resolved entity's own
    merge_key.

    Args:
        mentions: The entity mentions to look up.
        graph_store: Where the lookup runs.
        job_id: The in-flight Cutover Job's id, so the alias/node guards
            admit this job's own pending writes while excluding every
            other in-flight job's. None reads committed-only.

    Returns:
        A map from mention index to its matching Entity.
    """
    if not mentions:
        return {}
    merge_keys_by_label: dict[str, list[str]] = defaultdict(list)
    indices_by_merge_key: dict[str, list[int]] = defaultdict(list)
    for mention_index, mention in enumerate(mentions):
        merge_key = raw_entity_key(
            mention.label,
            mention.text,
            mention.chunk_id,
            mention.occurrence,
            extraction_id=mention.extraction_id,
        )
        merge_keys_by_label[mention.label].append(merge_key)
        indices_by_merge_key[merge_key].append(mention_index)

    entity_by_mention_index: dict[int, Entity] = {}
    for _label, merge_keys in merge_keys_by_label.items():
        unique_merge_keys = list(dict.fromkeys(merge_keys))
        if not unique_merge_keys:
            continue
        rows = await graph_store.execute_read(
            fetch_by_merge_keys_query(),
            {
                "merge_keys": unique_merge_keys,
                "job_id": str(job_id) if job_id is not None else None,
            },
        )
        for row in rows:
            entity = parse_entity_node(row.get("n"))
            if entity is None:
                continue
            queried_merge_key = row.get("merge_key")
            merge_key = (
                queried_merge_key
                if isinstance(queried_merge_key, str)
                else entity.merge_key
            )
            for mention_index in indices_by_merge_key.get(merge_key, []):
                if mentions[mention_index].label == entity.label:
                    entity_by_mention_index[mention_index] = entity
    return entity_by_mention_index


async def resolve_batch(
    mentions: list[ExtractedEntity],
    *,
    graph_store: GraphStore,
    tracer: Tracer | None,
    job_id: UUID | str | None = None,
) -> BatchResolution:
    """Find the persisted raw entity of each mention in one extraction batch.

    Mentions are not compared with each other or with candidates here. Each
    mention is one name in one passage, so only the exact lookup and the
    grouping by raw key run.

    Args:
        mentions: The batch's extracted mentions.
        graph_store: Where the exact-match read runs.
        tracer: Opens the exact-match span.
        job_id: The in-flight Cutover Job's id for the exact-match read.

    Returns:
        The exact matches and exact groups. ``result`` is None.
    """
    with get_tracer(tracer).start_as_current_span(
        "agrag.resolution.global_exact_match",
        attributes={"agrag.mention_count": len(mentions)},
    ) as span:
        exact_matches = await find_exact_matches(
            mentions, graph_store=graph_store, job_id=job_id
        )
        span.set_attribute("agrag.exact_match_hits", len(exact_matches))
    return BatchResolution(
        exact_matches=exact_matches,
        groups=exact_resolution_groups(mentions, exact_matches),
        result=None,
    )
