"""Tests for the extraction quality metrics.

Each test builds a predicted and a gold ``ExtractionResult`` for one chunk,
measures a fresh metric on them, and reads the scores back. No model runs.
"""

from uuid import UUID

import pytest
from deepeval.test_case import LLMTestCase

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.eval.extraction import (
    ExtractionGold,
    MicroScores,
    entity_quality_metric,
    extraction_case,
    micro_scores,
    per_type_scores,
    relation_quality_metric,
    run_extractor,
)
from agrag.ingestion.extract import Extractor


CHUNK_ID = UUID(int=1)


def _entity(label: str, start: int, end: int) -> ExtractedEntity:
    """Build a gold or predicted entity span."""
    return ExtractedEntity(
        chunk_id=CHUNK_ID, label=label, text="x", char_start=start, char_end=end
    )


def _relation(label: str, source: int, target: int) -> ExtractedRelation:
    """Build a relation between two entity positions."""
    return ExtractedRelation(
        chunk_id=CHUNK_ID, label=label, source_index=source, target_index=target
    )


def _result(
    entities: list[ExtractedEntity], relations: list[ExtractedRelation] | None = None
) -> ExtractionResult:
    """Build an extraction result for the fixed test chunk."""
    return ExtractionResult(
        entities=entities, relations=relations or [], extractor_name="test"
    )


def _entity_f1(
    predicted: ExtractionResult, gold: ExtractionResult
) -> tuple[float, float]:
    """Return the exact and relaxed entity F1 of one case."""
    scores = _pooled([extraction_case("text", predicted, gold)])
    return scores.entities_exact.f1, scores.entities_relaxed.f1


def _pooled(cases: list[LLMTestCase]) -> MicroScores:
    """Measure both metrics on every case and pool them."""
    metrics = []
    for case in cases:
        for build in (entity_quality_metric, relation_quality_metric):
            metric = build()
            metric.measure(case)
            metrics.append(metric)
    return micro_scores(metrics)


def _relation_score(
    predicted: ExtractionResult,
    gold: ExtractionResult,
    symmetric: frozenset[str] = frozenset(),
) -> float:
    """Return the exact relation F1 of one case."""
    metric = relation_quality_metric(symmetric_labels=symmetric)
    return metric.measure(extraction_case("text", predicted, gold))


class TestEntityQuality:
    """Entity F1 aligns predictions to gold one to one."""

    def test_one_trailing_character_counts_only_when_relaxed(self) -> None:
        """A span one character too long misses exact and hits relaxed."""
        exact, relaxed = _entity_f1(
            _result([_entity("kpi", 0, 10)]), _result([_entity("kpi", 0, 9)])
        )

        assert exact == 0.0
        assert relaxed == 1.0

    def test_same_span_with_another_label_does_not_align(self) -> None:
        """The label must match even when the span is identical."""
        exact, relaxed = _entity_f1(
            _result([_entity("cy", 0, 5)]), _result([_entity("py", 0, 5)])
        )

        assert exact == 0.0
        assert relaxed == 0.0

    def test_two_predictions_on_one_gold_span_leave_one_false_positive(self) -> None:
        """One prediction is a true positive and the other a false positive."""
        exact, _ = _entity_f1(
            _result([_entity("kpi", 0, 5), _entity("kpi", 0, 5)]),
            _result([_entity("kpi", 0, 5)]),
        )

        # precision 1/2, recall 1 -> F1 2/3
        assert exact == pytest.approx(2 / 3)

    @pytest.mark.parametrize(("predicted_end", "aligned"), [(2, True), (1, False)])
    def test_overlap_of_half_aligns_and_less_does_not(
        self, predicted_end: int, aligned: bool
    ) -> None:
        """Overlap exactly 0.5 aligns in relaxed mode. Just under does not."""
        gold = _result([_entity("kpi", 0, 4)])

        _, relaxed = _entity_f1(_result([_entity("kpi", 0, predicted_end)]), gold)

        assert (relaxed == 1.0) is aligned

    def test_best_overlap_wins_a_contested_gold_entity(self) -> None:
        """Of two overlapping predictions, the closer one takes the gold entity."""
        metric = entity_quality_metric()
        gold = _result([_entity("kpi", 0, 10)])
        predicted = _result([_entity("kpi", 0, 6), _entity("kpi", 0, 9)])

        metric.measure(extraction_case("text", predicted, gold))

        assert metric.score_breakdown["relaxed_y_pred"] == [1, 1]
        assert metric.score_breakdown["per_label"] == {
            "kpi": {"tp": 0, "fp": 2, "fn": 1}
        }

    def test_relaxed_alignment_maximizes_matches_before_overlap(self) -> None:
        """A lower-overlap first match must not block another valid match."""
        predicted = _result([_entity("kpi", 0, 10), _entity("kpi", 0, 6)])
        gold = _result([_entity("kpi", 0, 10), _entity("kpi", 2, 12)])

        _, relaxed = _entity_f1(predicted, gold)

        assert relaxed == 1.0

    @pytest.mark.parametrize(
        ("predicted", "gold", "f1"),
        [
            pytest.param([], [], 1.0, id="both-empty"),
            pytest.param([], [_entity("kpi", 0, 5)], 0.0, id="no-prediction"),
            pytest.param([_entity("kpi", 0, 5)], [], 0.0, id="no-gold"),
        ],
    )
    def test_exact_f1_when_a_side_is_empty(
        self,
        predicted: list[ExtractedEntity],
        gold: list[ExtractedEntity],
        f1: float,
    ) -> None:
        """Only an empty prediction against empty gold is a perfect score."""
        assert _entity_f1(_result(predicted), _result(gold))[0] == f1


class TestRelationQuality:
    """Relation F1 compares triples over the entity alignment."""

    GOLD = _result(
        [_entity("kpi", 0, 5), _entity("cy", 10, 15)], [_relation("REL", 0, 1)]
    )

    def test_matching_triple_scores_one(self) -> None:
        """A predicted relation between aligned endpoints matches gold."""
        predicted = _result(
            [_entity("kpi", 0, 5), _entity("cy", 10, 15)],
            [_relation("REL", 0, 1)],
        )

        assert _relation_score(predicted, self.GOLD) == 1.0

    def test_relation_with_an_unaligned_endpoint_is_a_false_positive(self) -> None:
        """A relation to a wrong entity counts against precision."""
        predicted = _result(
            [_entity("kpi", 0, 5), _entity("cy", 20, 25)],
            [_relation("REL", 0, 1)],
        )

        assert _relation_score(predicted, self.GOLD) == 0.0

    def test_reversed_endpoints_match_only_for_a_symmetric_label(self) -> None:
        """Endpoint order matters unless the label is declared symmetric."""
        predicted = _result(
            [_entity("cy", 10, 15), _entity("kpi", 0, 5)],
            [_relation("REL", 0, 1)],
        )

        assert _relation_score(predicted, self.GOLD) == 0.0
        assert _relation_score(predicted, self.GOLD, frozenset({"REL"})) == 1.0

    def test_both_empty_scores_one(self) -> None:
        """No gold relations and none predicted is a perfect score."""
        assert _relation_score(_result([]), _result([])) == 1.0


class TestMicroScores:
    """Micro scores pool counts over chunks."""

    def test_differs_from_the_mean_of_case_scores(self) -> None:
        """A large chunk weighs more than a small one."""
        small_gold = _result([_entity("kpi", 0, 5)], [])
        large_gold = _result([_entity("kpi", i * 10, i * 10 + 5) for i in range(9)], [])
        cases = [
            # Small chunk: found nothing. Case F1 0.
            extraction_case("a", _result([]), small_gold),
            # Large chunk: found all nine. Case F1 1.
            extraction_case("b", large_gold, large_gold),
        ]
        case_scores = []
        for case in cases:
            metric = entity_quality_metric()
            case_scores.append(metric.measure(case))

        scores = _pooled(cases)

        assert sum(case_scores) / 2 == 0.5
        # 9 true positives, 1 false negative: precision 1, recall 0.9.
        assert scores.entities_exact.f1 == pytest.approx(2 * 1 * 0.9 / 1.9)
        assert scores.entities_exact.recall == pytest.approx(0.9)

    def test_needs_both_metric_kinds(self) -> None:
        """A run with no relation metric cannot gate."""
        metric = entity_quality_metric()
        metric.measure(extraction_case("a", _result([]), _result([])))

        with pytest.raises(ValueError, match="relation"):
            micro_scores([metric])


class TestPerTypeScores:
    """Exact scores pool per-label counts over measured entity metrics."""

    def test_reports_every_type_with_its_gold_example_count(self) -> None:
        """Types with no prediction still get a score and an example count."""
        predicted = _result([_entity("Person", 0, 5)])
        gold = _result([_entity("Person", 0, 5), _entity("Organization", 10, 15)])
        first = entity_quality_metric()
        first.measure(extraction_case("text", predicted, gold))

        predicted = _result([_entity("Product", 20, 25)])
        gold = _result([_entity("Organization", 10, 15)])
        second = entity_quality_metric()
        second.measure(extraction_case("text", predicted, gold))

        scores = per_type_scores([first, second])

        assert scores["Person"].model_dump() == {
            "precision": 1.0,
            "recall": 1.0,
            "f1": 1.0,
            "examples": 1,
        }
        assert scores["Organization"].model_dump() == {
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "examples": 2,
        }
        assert scores["Product"].model_dump() == {
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "examples": 0,
        }

    def test_rejects_a_metric_without_a_per_label_breakdown(self) -> None:
        """A relation metric cannot contribute entity scores."""
        metric = relation_quality_metric()
        metric.measure(extraction_case("text", _result([]), _result([])))

        with pytest.raises(ValueError, match="per-label"):
            per_type_scores([metric])


class _FixedExtractor(Extractor):
    """Extractor that returns one fixed entity for every chunk."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        assert chunk.id is not None
        entity_ = ExtractedEntity(
            chunk_id=chunk.id,
            label="kpi",
            text=chunk.text[:3],
            char_start=0,
            char_end=3,
        )
        return ExtractionResult(
            entities=[entity_], relations=[], extractor_name="fixed"
        )


class TestRunExtractor:
    """run_extractor builds one case per gold item, in order."""

    async def test_returns_one_case_per_item_in_order(self) -> None:
        """Predictions come from the extractor and gold from the item."""
        schema = GraphSchema(
            name="s",
            version="1",
            entities=[EntityType(label="kpi", description="d")],
            relations=[],
        )
        items = [
            ExtractionGold(
                id=f"item-{i}",
                text=f"text {i}",
                gold=_result([_entity("kpi", 0, 3)]),
            )
            for i in range(20)
        ]

        cases = await run_extractor(_FixedExtractor(), items, schema)

        assert [case.input for case in cases] == [item.text for item in items]
        metric = entity_quality_metric()
        assert metric.measure(cases[0]) == 1.0

    @pytest.mark.parametrize("concurrency", [0, -1])
    async def test_rejects_concurrency_below_one(self, concurrency: int) -> None:
        """A zero limit would wait forever, so it raises before any call."""
        schema = GraphSchema(name="s", version="1", entities=[], relations=[])
        item = ExtractionGold(id="item", text="text", gold=_result([]))

        with pytest.raises(ValueError, match="concurrency"):
            await run_extractor(
                _FixedExtractor(), [item], schema, concurrency=concurrency
            )
