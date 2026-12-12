"""Extraction quality: entity and relation-triple F1 against gold annotations.

A gold annotation for one chunk is a hand-written ``ExtractionResult``. Scoring
has two steps. First, each predicted entity is aligned to a gold entity of the
same label. Second, each predicted relation is mapped through that alignment to
gold entity indices and compared as a ``(source, label, target)`` triple. Exact
alignment needs the same character span. Relaxed alignment needs an overlap
(intersection over union) of at least 0.5. Both are one to one: when several
predictions overlap gold entities, alignment maximizes valid pairs and then
total overlap. Unaligned predictions count as false positives.

Every case reports exact and relaxed results. The exact score gates. A large gap
between the two shows a span boundary problem, not a missed entity. The
counting is scikit-learn's ``precision_recall_fscore_support``. Use
``micro_scores`` for the dataset score, because a mean of per-chunk scores
weights a short chunk the same as a long one.
"""

import asyncio
import hashlib
from collections.abc import Iterable, Sequence
from typing import Literal, TypedDict, cast
from uuid import NAMESPACE_URL, uuid5

from deepeval.test_case import LLMTestCase
from pydantic import BaseModel
from scipy.optimize import linear_sum_assignment
from sklearn.metrics import precision_recall_fscore_support

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction import ExtractedEntity, ExtractionResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.provenance import TextProvenance
from agrag.eval.adapter import ScoreMetric, ScoreResult, parse_json_case, to_json_case
from agrag.ingestion.extract import Extractor, LLMExtractor


_CONCURRENCY = 8
_RELAXED_MIN_OVERLAP = 0.5
_ENTITY = "entity"
_RELATION = "relation"


class ExtractionGold(BaseModel):
    """One gold-annotated chunk of text.

    Attributes:
        id: A stable id for the item. It seeds the chunk and document ids.
        text: The chunk text the extractor reads.
        gold: The annotation. Entity offsets index into ``text``.
    """

    id: str
    text: str
    gold: ExtractionResult


class PrecisionRecallF1(BaseModel):
    """Precision, recall and F1.

    Attributes:
        precision: Correct predictions over all predictions.
        recall: Correct predictions over all gold items.
        f1: The harmonic mean of precision and recall.
    """

    precision: float
    recall: float
    f1: float


class MicroScores(BaseModel):
    """Dataset scores pooled over every item, for entities and relations.

    Attributes:
        entities_exact: Entity scores with exact span matching.
        entities_relaxed: Entity scores with overlap of at least 0.5.
        relations_exact: Relation triple scores over exact entity alignment.
        relations_relaxed: Relation triple scores over relaxed entity alignment.
    """

    entities_exact: PrecisionRecallF1
    entities_relaxed: PrecisionRecallF1
    relations_exact: PrecisionRecallF1
    relations_relaxed: PrecisionRecallF1


class TypeScores(BaseModel):
    """Exact-match precision, recall, F1 and example count for one entity type.

    Attributes:
        precision: Correct predictions over all predictions of the type.
        recall: Correct predictions over all gold entities of the type.
        f1: The harmonic mean of precision and recall.
        examples: Gold entities of the type, matched or missed.
    """

    precision: float
    recall: float
    f1: float
    examples: int


class LabelCounts(TypedDict):
    """True positives, false positives and false negatives for one entity label."""

    tp: int
    fp: int
    fn: int


class RelationBreakdown(TypedDict):
    """The ``score_breakdown`` of a relation quality metric for one case.

    The label lists are 0/1 values over the union of gold and predicted items:
    ``y_true`` marks gold items and ``y_pred`` marks predicted ones. The
    ``relaxed_`` lists use an overlap of at least 0.5 to align entities.
    """

    kind: Literal["entity", "relation"]
    y_true: list[int]
    y_pred: list[int]
    relaxed_y_true: list[int]
    relaxed_y_pred: list[int]


class EntityBreakdown(RelationBreakdown):
    """The ``score_breakdown`` of an entity quality metric for one case.

    ``per_label`` counts the exact-match results for each entity label.
    """

    per_label: dict[str, LabelCounts]


def extraction_case(
    chunk_text: str, predicted: ExtractionResult, gold: ExtractionResult
) -> LLMTestCase:
    """Build a test case that holds a predicted and a gold extraction.

    Args:
        chunk_text: The text the extractor read.
        predicted: The extractor output.
        gold: The gold annotation.

    Returns:
        A test case with serialized predicted and gold extractions.
    """
    return to_json_case(chunk_text, predicted, gold)


async def run_extractor(
    extractor: Extractor | LLMExtractor,
    items: Sequence[ExtractionGold],
    schema: GraphSchema,
    *,
    concurrency: int = _CONCURRENCY,
) -> list[LLMTestCase]:
    """Run an extractor over gold items and build one test case per item.

    Chunk and document ids come from the item id, so runs are repeatable.

    Args:
        extractor: The extractor under test.
        items: The gold-annotated chunks.
        schema: The schema the extractor works to.
        concurrency: The most extractor calls that run at once. Lower it for an
            endpoint that limits concurrent requests.

    Returns:
        One test case per item, in the order of ``items``.

    Raises:
        ValueError: ``concurrency`` is less than 1.
    """
    if concurrency < 1:
        raise ValueError(f"concurrency must be at least 1, got {concurrency}")
    semaphore = asyncio.Semaphore(concurrency)

    async def extract_item(item: ExtractionGold) -> LLMTestCase:
        chunk = Chunk(
            id=uuid5(NAMESPACE_URL, item.id),
            document_node_id=uuid5(NAMESPACE_URL, f"{item.id}#document"),
            content_hash=hashlib.sha256(item.text.encode("utf-8")).hexdigest(),
            text=item.text,
            provenance=TextProvenance(char_start=0, char_end=len(item.text)),
        )
        async with semaphore:
            predicted = await extractor.extract(chunk, schema)
        return extraction_case(item.text, predicted, item.gold)

    return list(await asyncio.gather(*(extract_item(item) for item in items)))


def entity_quality_metric(*, threshold: float = 0.0) -> ScoreMetric:
    """Build a metric for entity F1 on one test case.

    The case score is the exact F1. Use a new metric for each case, and pass the
    measured metrics to ``micro_scores``. The default threshold is 0 because the
    gate belongs on the dataset score.

    Args:
        threshold: The minimum case score that counts as success.

    Returns:
        A metric that scores exact entity F1 for one case.
    """
    return ScoreMetric("Entity quality", _score_entities, threshold)


def relation_quality_metric(
    *, symmetric_labels: frozenset[str] = frozenset(), threshold: float = 0.0
) -> ScoreMetric:
    """Build a metric for relation triple F1 on one test case.

    A relation counts only when both endpoints align to gold entities and the
    triple is in gold. Use a new metric for each case.

    Args:
        symmetric_labels: Relation labels with no direction. Their two endpoints
            are sorted before comparison.
        threshold: The minimum case score that counts as success.

    Returns:
        A metric that scores exact relation F1 for one case.
    """

    def scorer(test_case: LLMTestCase) -> ScoreResult:
        return _score_relations(test_case, symmetric_labels)

    return ScoreMetric("Relation quality", scorer, threshold)


def micro_scores(metrics: Iterable[ScoreMetric]) -> MicroScores:
    """Pool measured entity and relation metrics into dataset scores.

    Args:
        metrics: Metrics from ``entity_quality_metric`` and
            ``relation_quality_metric``, after ``measure``.

    Returns:
        Pooled exact and relaxed scores for entities and relations.

    Raises:
        ValueError: No entity metric or no relation metric was given.
    """
    pooled: dict[tuple[str, bool], tuple[list[int], list[int]]] = {
        (kind, relaxed): ([], [])
        for kind in (_ENTITY, _RELATION)
        for relaxed in (False, True)
    }
    seen: set[str] = set()
    for metric in metrics:
        # The metrics from this module store the TypedDict their scorer built.
        breakdown = cast(RelationBreakdown, metric.score_breakdown)
        kind = breakdown["kind"]
        seen.add(kind)
        exact_true, exact_pred = pooled[(kind, False)]
        exact_true += breakdown["y_true"]
        exact_pred += breakdown["y_pred"]
        relaxed_true, relaxed_pred = pooled[(kind, True)]
        relaxed_true += breakdown["relaxed_y_true"]
        relaxed_pred += breakdown["relaxed_y_pred"]
    for kind in (_ENTITY, _RELATION):
        if kind not in seen:
            raise ValueError(f"no measured {kind} metric to pool")
    return MicroScores(
        entities_exact=_scores(*pooled[(_ENTITY, False)]),
        entities_relaxed=_scores(*pooled[(_ENTITY, True)]),
        relations_exact=_scores(*pooled[(_RELATION, False)]),
        relations_relaxed=_scores(*pooled[(_RELATION, True)]),
    )


def per_type_scores(metrics: Iterable[ScoreMetric]) -> dict[str, TypeScores]:
    """Pool exact per-label counts over measured entity metrics.

    Args:
        metrics: Measured entity quality metrics, one per case.

    Returns:
        Exact scores and the gold example count for each entity label.

    Raises:
        ValueError: A metric has no per-label breakdown.
    """
    pooled: dict[str, LabelCounts] = {}
    for metric in metrics:
        breakdown = metric.score_breakdown
        if breakdown is None or "per_label" not in breakdown:
            raise ValueError("a metric has no per-label breakdown")
        for label, counts in cast(EntityBreakdown, breakdown)["per_label"].items():
            entry = pooled.setdefault(label, LabelCounts(tp=0, fp=0, fn=0))
            entry["tp"] += counts["tp"]
            entry["fp"] += counts["fp"]
            entry["fn"] += counts["fn"]
    result: dict[str, TypeScores] = {}
    for label, counts in pooled.items():
        exact = _scores(*_encode(counts["tp"], counts["fp"], counts["fn"]))
        result[label] = TypeScores(
            precision=exact.precision,
            recall=exact.recall,
            f1=exact.f1,
            examples=counts["tp"] + counts["fn"],
        )
    return result


def _overlap(a: ExtractedEntity, b: ExtractedEntity) -> float:
    """Return the intersection over union of two character spans."""
    if (
        a.char_start is None
        or a.char_end is None
        or b.char_start is None
        or b.char_end is None
    ):
        return 0.0
    inside = min(a.char_end, b.char_end) - max(a.char_start, b.char_start)
    if inside <= 0:
        return 0.0
    return inside / (max(a.char_end, b.char_end) - min(a.char_start, b.char_start))


def _align(
    predicted: list[ExtractedEntity], gold: list[ExtractedEntity], min_overlap: float
) -> dict[int, int]:
    """Align entities by maximum cardinality, then total overlap."""
    aligned: dict[int, int] = {}
    labels = {entity.label for entity in (*predicted, *gold)}
    for label in labels:
        predicted_indices = [
            index for index, entity in enumerate(predicted) if entity.label == label
        ]
        gold_indices = [
            index for index, entity in enumerate(gold) if entity.label == label
        ]
        if not predicted_indices or not gold_indices:
            continue

        cardinality_bonus = min(len(predicted_indices), len(gold_indices)) + 1
        weights = [[0.0] * len(gold_indices) for _ in predicted_indices]
        for row, predicted_index in enumerate(predicted_indices):
            for column, gold_index in enumerate(gold_indices):
                overlap = _overlap(predicted[predicted_index], gold[gold_index])
                if overlap >= min_overlap:
                    weights[row][column] = cardinality_bonus + overlap

        rows, columns = linear_sum_assignment(weights, maximize=True)
        for row, column in zip(rows, columns, strict=True):
            if weights[row][column] > cardinality_bonus:
                aligned[predicted_indices[row]] = gold_indices[column]
    return aligned


def _encode(
    true_positives: int, false_positives: int, false_negatives: int
) -> tuple[list[int], list[int]]:
    """Return 0/1 label lists over the union of gold and predicted items."""
    y_true = [1] * true_positives + [0] * false_positives + [1] * false_negatives
    y_pred = [1] * true_positives + [1] * false_positives + [0] * false_negatives
    return y_true, y_pred


def _scores(y_true: list[int], y_pred: list[int]) -> PrecisionRecallF1:
    """Score label lists. No gold and no predictions is a perfect score."""
    if not y_true:
        return PrecisionRecallF1(precision=1.0, recall=1.0, f1=1.0)
    precision, recall, f1, _ = precision_recall_fscore_support(
        y_true, y_pred, average="binary", zero_division=0
    )
    return PrecisionRecallF1(
        precision=float(precision), recall=float(recall), f1=float(f1)
    )


def _triple(
    source: int, label: str, target: int, symmetric: frozenset[str]
) -> tuple[int, str, int]:
    """Return the comparison key of a relation, sorting endpoints if symmetric."""
    if label in symmetric and source > target:
        source, target = target, source
    return (source, label, target)


def _entity_breakdown(
    predicted: ExtractionResult, gold: ExtractionResult, min_overlap: float
) -> tuple[list[int], list[int], dict[str, LabelCounts]]:
    """Return label lists and per-label counts for one alignment mode."""
    aligned = _align(predicted.entities, gold.entities, min_overlap)
    hits = len(aligned)
    y_true, y_pred = _encode(
        hits, len(predicted.entities) - hits, len(gold.entities) - hits
    )
    per_label: dict[str, LabelCounts] = {}
    for label in {e.label for e in (*predicted.entities, *gold.entities)}:
        per_label[label] = LabelCounts(tp=0, fp=0, fn=0)
    for i, entity in enumerate(predicted.entities):
        if i in aligned:
            per_label[entity.label]["tp"] += 1
        else:
            per_label[entity.label]["fp"] += 1
    gold_hits = set(aligned.values())
    for j, entity in enumerate(gold.entities):
        if j not in gold_hits:
            per_label[entity.label]["fn"] += 1
    return y_true, y_pred, per_label


def _score_entities(test_case: LLMTestCase) -> ScoreResult:
    """Score the entities of one case with exact and relaxed alignment."""
    predicted, gold = parse_json_case(test_case, ExtractionResult)
    y_true, y_pred, per_label = _entity_breakdown(predicted, gold, 1.0)
    relaxed_true, relaxed_pred, _ = _entity_breakdown(
        predicted, gold, _RELAXED_MIN_OVERLAP
    )
    exact = _scores(y_true, y_pred)
    relaxed = _scores(relaxed_true, relaxed_pred)
    breakdown = EntityBreakdown(
        kind=_ENTITY,
        y_true=y_true,
        y_pred=y_pred,
        relaxed_y_true=relaxed_true,
        relaxed_y_pred=relaxed_pred,
        per_label=per_label,
    )
    return ScoreResult(
        exact.f1,
        f"exact F1 {exact.f1:.2f}, relaxed F1 {relaxed.f1:.2f}",
        dict(breakdown),
    )


def _relation_labels(
    predicted: ExtractionResult,
    gold: ExtractionResult,
    min_overlap: float,
    symmetric: frozenset[str],
) -> tuple[list[int], list[int]]:
    """Return label lists for the relation triples of one alignment mode."""
    aligned = _align(predicted.entities, gold.entities, min_overlap)
    gold_triples = {
        _triple(r.source_index, r.label, r.target_index, symmetric)
        for r in gold.relations
    }
    matched: set[tuple[int, str, int] | None] = set()
    false_positives = 0
    for relation in predicted.relations:
        source = aligned.get(relation.source_index)
        target = aligned.get(relation.target_index)
        triple = (
            None
            if source is None or target is None
            else _triple(source, relation.label, target, symmetric)
        )
        if triple in gold_triples and triple not in matched:
            matched.add(triple)
        else:
            false_positives += 1
    return _encode(len(matched), false_positives, len(gold_triples) - len(matched))


def _score_relations(test_case: LLMTestCase, symmetric: frozenset[str]) -> ScoreResult:
    """Score the relation triples of one case with exact and relaxed alignment."""
    predicted, gold = parse_json_case(test_case, ExtractionResult)
    y_true, y_pred = _relation_labels(predicted, gold, 1.0, symmetric)
    relaxed_true, relaxed_pred = _relation_labels(
        predicted, gold, _RELAXED_MIN_OVERLAP, symmetric
    )
    exact = _scores(y_true, y_pred)
    relaxed = _scores(relaxed_true, relaxed_pred)
    breakdown = RelationBreakdown(
        kind=_RELATION,
        y_true=y_true,
        y_pred=y_pred,
        relaxed_y_true=relaxed_true,
        relaxed_y_pred=relaxed_pred,
    )
    return ScoreResult(
        exact.f1,
        f"exact F1 {exact.f1:.2f}, relaxed F1 {relaxed.f1:.2f}",
        dict(breakdown),
    )
