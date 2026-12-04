"""Tests the extraction benchmark record written for a labeled set.

The extractor is a boundary fake, so this proves the record, scoring and file
placement without a model call or a download.
"""

from pathlib import Path
from uuid import UUID

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.eval import ExtractionGold
from agrag.ingestion.extract import Extractor
from benchmarks.harness.extraction import run_extraction
from benchmarks.harness.record import (
    EXTRACTION_RECORD_NAME,
    ExtractionRecord,
    sha256_file,
)
from tests.unit.benchmarks.fakes import make_code


FIXTURE = (
    Path(__file__).parents[3]
    / "benchmarks"
    / "fixtures"
    / "extraction"
    / "kpi_edgar"
    / "kpi_edgar_test_slice.jsonl"
)
SCHEMA = GraphSchema(
    name="extraction_benchmark",
    version="1",
    entities=[EntityType(label="Person", description="A person.")],
    relations=[],
)


def _entity(start: int, end: int) -> ExtractedEntity:
    """Build a gold Person span for the fixed test text."""
    return ExtractedEntity(
        chunk_id=UUID(int=1),
        label="Person",
        text="person",
        char_start=start,
        char_end=end,
    )


class _FirstItemGoldExtractor(Extractor):
    """Return the first item's gold entities and nothing for later items."""

    def __init__(self, first: ExtractionGold) -> None:
        """Bind the result the first item should get."""
        self.first = first

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Answer the first chunk with gold spans and the rest with an empty result."""
        if chunk.text != self.first.text:
            return ExtractionResult(entities=[], relations=[], extractor_name="stub")
        return ExtractionResult(
            entities=[
                entity.model_copy(update={"chunk_id": chunk.id})
                for entity in self.first.gold.entities
            ],
            relations=[
                relation.model_copy(update={"chunk_id": chunk.id})
                for relation in self.first.gold.relations
            ],
            extractor_name="stub",
        )


class TestExtractionBenchmark:
    """The run record ties scores to the extractor, dataset and code."""

    async def test_writes_per_type_scores_and_the_extractor_model(
        self, tmp_path: Path
    ) -> None:
        """The record holds hand-counted examples and the extractor identity."""
        first = ExtractionGold(
            id="1",
            text="Ada Lovelace",
            gold=ExtractionResult(
                entities=[_entity(0, 3), _entity(4, 12)],
                relations=[],
                extractor_name="gold",
            ),
        )
        second = ExtractionGold(
            id="2",
            text="Grace Hopper",
            gold=ExtractionResult(
                entities=[_entity(0, 5)], relations=[], extractor_name="gold"
            ),
        )
        extractor_model = {"model_id": "stub-model", "provider": "stub"}
        results_dir = tmp_path / "results" / "extraction"
        reports_dir = tmp_path / "reports" / "extraction"
        code = make_code()

        _, path = await run_extraction(
            "kpi_edgar",
            _FirstItemGoldExtractor(first),
            extractor_model,
            [first, second],
            SCHEMA,
            dataset_sha256=sha256_file(FIXTURE),
            code=code,
            extractor_settings={"entity_threshold": 0.5},
            results_dir=results_dir,
            reports_dir=reports_dir,
        )

        assert path.name == EXTRACTION_RECORD_NAME
        assert path.is_relative_to(results_dir)
        written = ExtractionRecord.model_validate_json(path.read_text())
        assert written.per_type["Person"].examples == 3
        assert written.extractor == extractor_model
        assert written.extractor_settings == {"entity_threshold": 0.5}
        assert written.dataset_sha256 == sha256_file(FIXTURE)
        assert written.code.git_dirty is False

    async def test_a_changed_schema_leaves_a_different_record_identity(
        self, tmp_path: Path
    ) -> None:
        """The record distinguishes runs whose schema would change extraction."""
        item = ExtractionGold(
            id="1",
            text="Ada Lovelace",
            gold=ExtractionResult(
                entities=[_entity(0, 3), _entity(4, 12)],
                relations=[],
                extractor_name="gold",
            ),
        )
        labels = {"model_id": "stub-model", "provider": "stub"}
        options = {
            "dataset_sha256": sha256_file(FIXTURE),
            "code": make_code(),
            "extractor_settings": {},
            "results_dir": tmp_path / "results",
            "reports_dir": tmp_path / "reports",
        }
        original_record, _ = await run_extraction(
            "kpi_edgar",
            _FirstItemGoldExtractor(item),
            labels,
            [item],
            SCHEMA,
            **options,
        )
        changed_schema = SCHEMA.model_copy(
            update={
                "entities": [
                    EntityType(label="Person", description="A different person.")
                ]
            }
        )
        changed_record, _ = await run_extraction(
            "kpi_edgar",
            _FirstItemGoldExtractor(item),
            labels,
            [item],
            changed_schema,
            **options,
        )

        assert original_record.schema_sha256 != changed_record.schema_sha256
        assert original_record.dataset_sha256 == changed_record.dataset_sha256

    async def test_reversed_endpoints_count_for_an_undirected_relation(
        self, tmp_path: Path
    ) -> None:
        """A relation with no direction scores the same either way round."""
        entities = [_entity(0, 6), _entity(7, 13)]
        gold = ExtractionResult(
            entities=entities,
            relations=[
                ExtractedRelation(
                    chunk_id=UUID(int=1),
                    label="LINKS",
                    source_index=0,
                    target_index=1,
                )
            ],
            extractor_name="gold",
        )
        item = ExtractionGold(id="1", text="person person", gold=gold)
        reversed_gold = gold.model_copy(
            update={
                "relations": [
                    gold.relations[0].model_copy(
                        update={"source_index": 1, "target_index": 0}
                    )
                ]
            }
        )

        record, _ = await run_extraction(
            "kpi_edgar",
            _FirstItemGoldExtractor(item.model_copy(update={"gold": reversed_gold})),
            {"model_id": "stub-model", "provider": "stub"},
            [item],
            SCHEMA,
            dataset_sha256=sha256_file(FIXTURE),
            code=make_code(),
            extractor_settings={},
            symmetric_labels=frozenset({"LINKS"}),
            results_dir=tmp_path / "results",
            reports_dir=tmp_path / "reports",
        )

        assert record.scores.relations_exact.f1 == 1.0
