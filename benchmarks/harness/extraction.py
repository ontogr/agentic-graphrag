"""The extraction benchmark: score a labeled set with one extractor."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.eval import (
    ExtractionGold,
    entity_quality_metric,
    micro_scores,
    per_type_scores,
    relation_quality_metric,
    run_extractor,
)
from agrag.ingestion.extract import Extractor, LLMExtractor
from benchmarks.harness.record import (
    REPORTS_DIR,
    RESULTS_DIR,
    CodeIdentity,
    ExtractionRecord,
    ModelInfo,
    write_extraction_record,
)
from benchmarks.models import canonical_sha256


async def run_extraction(
    name: str,
    extractor: Extractor | LLMExtractor,
    extractor_model: ModelInfo,
    items: Sequence[ExtractionGold],
    schema: GraphSchema,
    *,
    dataset_sha256: str,
    code: CodeIdentity,
    extractor_settings: Mapping[str, Any],
    symmetric_labels: frozenset[str] = frozenset(),
    results_dir: Path = RESULTS_DIR / "extraction",
    reports_dir: Path = REPORTS_DIR / "extraction",
) -> tuple[ExtractionRecord, Path]:
    """Score one extractor on a labeled set and write its record.

    Writes under ``results_dir`` when ``code.git_dirty`` is false, otherwise
    under ``reports_dir``. The only model call is the extractor's.

    Args:
        name: The labeled set name, used in the record and the run directory.
        extractor: The extractor under test.
        extractor_model: The extractor's model id and provider.
        items: The gold-annotated chunks.
        schema: The schema the extractor works to.
        dataset_sha256: Hash of the labeled set file.
        code: Identity of the code that ran the benchmark.
        extractor_settings: The settings that shape the extractor's output,
            without credentials or endpoints.
        symmetric_labels: Relation labels with no direction. Their endpoints
            match either way round.
        results_dir: Root for clean runs meant to be committed.
        reports_dir: Root for runs from a dirty tree.

    Returns:
        The record and the path of the written record.

    Raises:
        ValueError: ``items`` is empty.
    """
    if not items:
        raise ValueError("items must not be empty")
    cases = await run_extractor(extractor, items, schema)
    entity_metrics = []
    relation_metrics = []
    for case in cases:
        entity_metric = entity_quality_metric()
        relation_metric = relation_quality_metric(symmetric_labels=symmetric_labels)
        entity_metric.measure(case)
        relation_metric.measure(case)
        entity_metrics.append(entity_metric)
        relation_metrics.append(relation_metric)
    scores = micro_scores([*entity_metrics, *relation_metrics])
    per_type = per_type_scores(entity_metrics)

    now = datetime.now(UTC)
    run_id = (
        f"{now:%Y%m%dT%H%M%SZ}-{name}-extraction-"
        f"{extractor_model['provider']}-{uuid4().hex[:6]}"
    )
    record = ExtractionRecord(
        run_id=run_id,
        created_at=now.isoformat(timespec="seconds"),
        dataset=name,
        dataset_sha256=dataset_sha256,
        schema_sha256=canonical_sha256(schema.model_dump(mode="json")),
        extractor=extractor_model,
        extractor_settings=dict(extractor_settings),
        code=code,
        items=len(items),
        scores=scores,
        per_type=per_type,
    )
    base = results_dir if not code.git_dirty else reports_dir
    return record, write_extraction_record(record, base / name / run_id)
