"""Entity resolution: deciding which ExtractedEntity mentions are the same thing."""

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from opentelemetry.trace import Tracer
from pydantic import BaseModel

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.text import normalize_text as _normalize
from agrag.ingestion.resolve.candidate_source import CandidateSource
from agrag.ingestion.resolve.zone_classifier import name_pair_gate
from agrag.observability import get_tracer


class ResolutionGroup(BaseModel):
    """One set of ExtractedEntity indices resolution decided are the same entity.

    Attributes:
        entity_indices: Indices into the entity list passed to Resolver.resolve.
            A group of one means resolution found no match for that entity.
    """

    entity_indices: list[int]


class ResolvedMatch(BaseModel):
    """One confirmed non-exact match between two input entity indices.

    Exact-name identity matches group mentions but do not create a match-graph
    edge. Every other confirmed comparator decision creates one record.
    Similarity retains candidate evidence separately from the comparator score.
    A batch id identifies a model request, when one made the decision.
    """

    left_index: int
    right_index: int
    comparator: str
    score: float | None = None
    reasoning: str | None = None
    decided_at: datetime
    similarity: float | None = None
    batch_id: UUID | None = None


class ResolutionResult(BaseModel):
    """The groups and non-exact evidence of one pass.

    Attributes:
        groups: One group per transitively connected mention set.
        matches: Evidence for every confirmed non-exact pair.
    """

    groups: list[ResolutionGroup]
    matches: list[ResolvedMatch]


class ComparisonVerdict(StrEnum):
    """A Comparator's verdict on one entity pair.

    Attributes:
        MATCH: The comparator is confident these are the same entity.
        NO_MATCH: The comparator is confident these are different entities.
        UNCERTAIN: No decision. The next comparator gets a turn, and a caller
            must not treat it as a rejection.
    """

    MATCH = "match"
    NO_MATCH = "no_match"
    UNCERTAIN = "uncertain"


class ComparisonResult(BaseModel):
    """The verdict and evidence produced by one comparator."""

    verdict: ComparisonVerdict
    score: float | None = None
    reasoning: str | None = None


class Comparator(ABC):
    """One matching strategy a Resolver runs against a candidate pair."""

    @abstractmethod
    async def compare(
        self, left: ExtractedEntity, right: ExtractedEntity
    ) -> ComparisonVerdict:
        """Compare two entities.

        Args:
            left: The first entity.
            right: The second entity.

        Returns:
            This comparator's verdict. UNCERTAIN defers to the next comparator.
        """

    async def compare_with_evidence(
        self, left: ExtractedEntity, right: ExtractedEntity
    ) -> ComparisonResult:
        """Compare two entities and retain any available decision evidence."""
        return ComparisonResult(verdict=await self.compare(left, right))


class ExactMatch(Comparator):
    """Matches when normalized text is identical. Never returns NO_MATCH."""

    async def compare(
        self, left: ExtractedEntity, right: ExtractedEntity
    ) -> ComparisonVerdict:
        """Return MATCH on identical normalized text, else UNCERTAIN."""
        if _normalize(left.text) == _normalize(right.text):
            return ComparisonVerdict.MATCH
        return ComparisonVerdict.UNCERTAIN


class FuzzyMatch(Comparator):
    """Fast-path accepter for near-identical names. Never returns NO_MATCH.

    Whether two similar names are the same thing is asked after the commit,
    where descriptions and passages are available.

    Attributes:
        match_above: A similarity score at or above this is a match.
    """

    def __init__(self, *, match_above: float = 0.97) -> None:
        """Create a comparator with the configured fast-path threshold."""
        self.match_above = match_above

    async def compare(
        self, left: ExtractedEntity, right: ExtractedEntity
    ) -> ComparisonVerdict:
        """Return a verdict from token-sort-ratio similarity."""
        return (await self.compare_with_evidence(left, right)).verdict

    async def compare_with_evidence(
        self, left: ExtractedEntity, right: ExtractedEntity
    ) -> ComparisonResult:
        """Compare two entities and include their token-sort similarity."""
        from rapidfuzz import fuzz  # noqa: PLC0415

        score = (
            fuzz.token_sort_ratio(_normalize(left.text), _normalize(right.text)) / 100
        )
        if score >= self.match_above:
            verdict = ComparisonVerdict.MATCH
        else:
            verdict = ComparisonVerdict.UNCERTAIN
        return ComparisonResult(verdict=verdict, score=score)


def _group_matches(entity_count: int, edges: list[tuple[int, int]]) -> list[list[int]]:
    """Return groups of transitively connected indices from confirmed-match edges.

    Union-find with path compression. Every index from 0 to entity_count - 1
    appears in exactly one returned group, including entities with no edges,
    which each form their own group of one.

    Args:
        entity_count: The total number of entities, including ones with no
            confirmed matches.
        edges: Pairs of indices a MATCH verdict connected.

    Returns:
        The groups, each a list of entity indices. Group order is arbitrary.
    """
    parent = list(range(entity_count))

    def find(index: int) -> int:
        """Return index's group representative, compressing the path to it."""
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left, right in edges:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[left_root] = right_root

    groups: dict[int, list[int]] = {}
    for index in range(entity_count):
        groups.setdefault(find(index), []).append(index)
    return list(groups.values())


def _match_record(
    left: int,
    right: int,
    *,
    comparator: str,
    score: float | None = None,
    reasoning: str | None = None,
    similarity: float | None = None,
) -> ResolvedMatch:
    """Build a ResolvedMatch stamped with the current time."""
    return ResolvedMatch(
        left_index=left,
        right_index=right,
        comparator=comparator,
        score=score,
        reasoning=reasoning,
        decided_at=datetime.now(UTC),
        similarity=similarity,
    )


def _constrain_matches(
    entity_count: int,
    edges: list[tuple[int, int]],
    matches: list[ResolvedMatch],
    cannot_link: set[tuple[int, int]],
) -> set[tuple[int, int]]:
    """Reject weaker edges that would connect a forbidden pair transitively.

    Comparator score ranks edges first, with candidate similarity when no score
    is available. Index pairs break ties. Exact identity edges rank first.
    """
    if not cannot_link:
        return set()
    parent = list(range(entity_count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    confidence = {
        (match.left_index, match.right_index): (
            match.score if match.score is not None else match.similarity or 0.0
        )
        for match in matches
    }
    rejected: set[tuple[int, int]] = set()
    for left, right in sorted(
        edges,
        key=lambda pair: (-confidence.get(pair, 1.0), pair in confidence, pair),
    ):
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            continue
        if any(
            {find(first), find(second)} == {left_root, right_root}
            for first, second in cannot_link
        ):
            rejected.add((left, right))
        else:
            parent[left_root] = right_root
    return rejected


class Resolver:
    """Merges blocked candidate pairs whose names are equal or near-identical.

    Exact identity groups mentions without evidence, and a near-identical fuzzy
    score merges them with evidence. Every other pair stays apart.
    """

    def __init__(
        self,
        *,
        comparators: list[Comparator],
        candidate_source: CandidateSource,
        tracer: Tracer | None = None,
    ) -> None:
        """Create a resolver from comparators and a candidate source.

        Args:
            comparators: The ExactMatch and FuzzyMatch tiers, each picked out
                by type. A missing one falls back to its defaults.
            candidate_source: Narrows which pairs get compared at all.
            tracer: Opens this resolver's spans.
        """
        self.comparators = comparators
        self.candidate_source = candidate_source
        self._tracer = get_tracer(tracer)
        self._exact = next(
            (c for c in comparators if isinstance(c, ExactMatch)), ExactMatch()
        )
        self._fuzzy = next(
            (c for c in comparators if isinstance(c, FuzzyMatch)), FuzzyMatch()
        )

    async def resolve(
        self,
        entities: list[ExtractedEntity],
        *,
        similarity_by_pair: dict[tuple[int, int], float] | None = None,
        chunk_ids_by_index: dict[int, set[UUID]] | None = None,
        already_decided_pairs: set[tuple[int, int]] | None = None,
        blocked_pairs: set[tuple[int, int]] | None = None,
    ) -> ResolutionResult:
        """Resolve entity groups and retain each confirmed non-exact match.

        Args:
            entities: The entities to resolve. Only entities passed in the
                same call are ever compared against each other — resolving
                against previously-resolved entities from an earlier call is
                not supported by this Resolver.
            similarity_by_pair: Already-known similarity scores keyed by
                ``(min(left, right), max(left, right))``, such as an ANN
                backend's hit score. Recorded on matches. Not mutated.
            chunk_ids_by_index: Actual source chunks per mention or persisted entity.
                Omitted entries mean unknown; None uses mention chunk ids.
            already_decided_pairs: Previously joined pairs to count, not skip.
            blocked_pairs: Pairs with a keep apart block, never merged.

        Returns:
            Groups and evidence.
        """
        with self._tracer.start_as_current_span(
            "agrag.resolution.resolve", attributes={"agrag.entity_count": len(entities)}
        ) as span:
            pairs: list[tuple[int, int]] = []
            compared: set[tuple[int, int]] = set()
            for index in range(len(entities)):
                candidates = await self.candidate_source.candidates_for(index, entities)
                for candidate_index in candidates:
                    pair = (min(index, candidate_index), max(index, candidate_index))
                    if pair in compared:
                        continue
                    compared.add(pair)
                    pairs.append(pair)
            gated: set[tuple[int, int]] = set()
            counts = {"long_name": 0, "digit_mismatch": 0}
            for left, right in pairs:
                first, second = entities[left].text, entities[right].text
                if _normalize(first) == _normalize(second):
                    continue
                reason = name_pair_gate(first, second)
                if reason is not None:
                    counts[reason] += 1
                    gated.add((left, right))
            gated.update(blocked_pairs or ())
            source_chunks_by_index = (
                chunk_ids_by_index
                if chunk_ids_by_index is not None
                else {index: {entity.chunk_id} for index, entity in enumerate(entities)}
            )
            span.set_attribute(
                "agrag.same_chunk_pairs",
                sum(
                    bool(
                        source_chunks_by_index.get(left, set())
                        & source_chunks_by_index.get(right, set())
                    )
                    for left, right in pairs
                ),
            )
            span.set_attribute(
                "agrag.already_decided_pairs",
                len(compared & (already_decided_pairs or set())),
            )
            edges, matches = await self._resolve_pairs(
                [pair for pair in pairs if pair not in gated],
                entities,
                similarity_by_pair or {},
            )
            rejected = _constrain_matches(len(entities), edges, matches, gated)
            edges = [edge for edge in edges if edge not in rejected]
            matches = [
                match
                for match in matches
                if (match.left_index, match.right_index) not in rejected
            ]
            span.set_attribute("agrag.pair_count", len(pairs))
            span.set_attribute("agrag.long_name_pairs", counts["long_name"])
            span.set_attribute("agrag.digit_mismatch_pairs", counts["digit_mismatch"])
            groups = _group_matches(len(entities), edges)
            return ResolutionResult(
                groups=[ResolutionGroup(entity_indices=group) for group in groups],
                matches=matches,
            )

    async def _resolve_pairs(
        self,
        pairs: list[tuple[int, int]],
        entities: list[ExtractedEntity],
        similarity_by_pair: dict[tuple[int, int], float],
    ) -> tuple[list[tuple[int, int]], list[ResolvedMatch]]:
        """Merge the pairs with equal or near-identical names."""
        edges: list[tuple[int, int]] = []
        matches: list[ResolvedMatch] = []
        with self._tracer.start_as_current_span(
            "agrag.resolution.exact_fuzzy_pass",
            attributes={"agrag.pair_count": len(pairs)},
        ) as span:
            for left, right in pairs:
                if (
                    await self._exact.compare(entities[left], entities[right])
                    is ComparisonVerdict.MATCH
                ):
                    edges.append((left, right))
                    continue
                evidence = await self._fuzzy.compare_with_evidence(
                    entities[left], entities[right]
                )
                if evidence.verdict is ComparisonVerdict.MATCH:
                    edges.append((left, right))
                    matches.append(
                        _match_record(
                            left,
                            right,
                            comparator="fuzzy_fast_path",
                            score=evidence.score,
                            reasoning=evidence.reasoning,
                            similarity=similarity_by_pair.get((left, right)),
                        )
                    )
                    continue
            span.set_attribute("agrag.exact_match_count", len(edges))
            span.set_attribute("agrag.fuzzy_fast_path_count", len(matches))
        return edges, matches
