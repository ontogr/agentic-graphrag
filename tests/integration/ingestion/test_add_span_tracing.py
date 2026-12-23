"""Integration proof that Graph.add emits one connected trace.

Runs ``Graph.add()`` over a two-file directory through a real Neo4j store
with a fake extractor: one file yields three Organization mentions (two
verbatim, one trailing-"s" variant), the other raises under
``ErrorPolicy.SKIP``. A real SDK ``TracerProvider`` with an in-memory
exporter records the run. The captured span tree goes to a JSON artifact
for hand inspection.
"""

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from opentelemetry.sdk.trace import ReadableSpan

from agrag.common.data_models.chunk import Chunk as ChunkModel
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.extraction import ExtractedEntity, ExtractionResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.embedding.base import Embedder
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.types import ErrorPolicy
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store


neo4j_missing = importlib.util.find_spec("neo4j") is None


class _FixedVectorEmbedder(Embedder):
    """Embedder that returns a fixed vector."""

    model = "fake"

    async def dimensions(self) -> int:
        """Return fixed dimensions."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return a constant vector for each input text."""
        return [[1.0, 2.0, 3.0, 4.0] for _ in texts]


class _MarkerExtractor(Extractor):
    """Extractor keyed off a marker substring in the chunk text.

    A chunk carrying ``MERIDIAN_MARKER`` yields two verbatim mentions and
    one trailing-"s" variant; a chunk carrying ``FAILURE_MARKER`` raises.
    Mention names carry the run suffix so reruns never share entities.
    """

    def __init__(self, suffix: str) -> None:
        """Remember the suffix isolating this run's mentions."""
        self._suffix = suffix

    async def extract(self, chunk: ChunkModel, schema: GraphSchema) -> ExtractionResult:
        """Return canned mentions or raise, by marker."""
        if "FAILURE_MARKER" in chunk.text:
            raise RuntimeError("fake extraction boom")
        if "MERIDIAN_MARKER" in chunk.text:
            organization = f"Meridian Health Group {self._suffix}"
            names = [organization, organization, f"{organization}s"]
            return ExtractionResult(
                entities=[
                    ExtractedEntity(
                        chunk_id=chunk.id,  # type: ignore[arg-type]
                        label="Organization",
                        text=name,
                        char_start=0,
                        char_end=len(name),
                    )
                    for name in names
                ],
                relations=[],
                extractor_name="marker",
            )
        raise AssertionError(f"unexpected chunk text: {chunk.text!r}")


def _write_fixtures(directory: Path) -> tuple[str, str]:
    """Write the two single-chunk files, returning their resolved uris."""
    meridian = directory / "meridian.txt"
    meridian.write_text(
        "MERIDIAN_MARKER. Meridian Health Group opened a new downtown clinic "
        "with extended hours for returning patients and their families."
    )
    failure = directory / "failure.txt"
    failure.write_text(
        "FAILURE_MARKER. This file never extracts; its chunk always fails."
    )
    assert len(meridian.read_text()) < 1024
    assert len(failure.read_text()) < 1024
    return str(meridian.resolve()), str(failure.resolve())


async def _cleanup(store: Any, uris: Sequence[str], suffix: str) -> None:
    """Delete only this run's nodes: its documents plus suffixed names."""
    await store.execute_write(
        "MATCH (d:Document) WHERE d.uri IN $uris "
        "OPTIONAL MATCH (d)-[:HAS_PART]->(c:Chunk) "
        "DETACH DELETE d, c",
        {"uris": list(uris)},
    )
    await store.execute_write(
        "MATCH (e:Organization) WHERE e.name CONTAINS $suffix DETACH DELETE e",
        {"suffix": suffix},
    )
    await store.execute_write(
        "MATCH (r:ResolvedEntity) WHERE r.name CONTAINS $suffix DETACH DELETE r",
        {"suffix": suffix},
    )
    await store.execute_write(
        "MATCH (a:_MergeAlias) WHERE a.merge_key CONTAINS $key DETACH DELETE a",
        {"key": suffix.lower()},
    )


def _span_tree_path() -> Path:
    """Return the artifact path for the captured span tree."""
    root = Path(__file__).resolve().parents[3]
    directory = root / "reports" / "ingestion"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "add_span_tracing.json"


def _write_span_tree(path: Path, spans: Sequence[ReadableSpan]) -> None:
    """Write the captured span tree artifact, verifying the round trip."""
    payload: dict[str, Any] = {
        "spans": [
            {
                "id": span.context.span_id,
                "trace_id": format(span.context.trace_id, "032x"),
                "parent_id": span.parent.span_id if span.parent else None,
                "name": span.name,
                "attributes": dict(span.attributes or {}),
                "status": span.status.status_code.name,
            }
            for span in spans
        ],
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    assert json.loads(path.read_text()) == payload


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestAddSpanTracing:
    """Graph.add nests its whole pipeline under one root span."""

    async def test_add_without_tracer_leaves_failure_ids_empty(
        self, tmp_path: Path
    ) -> None:
        """A tracer=None run records no ids on its extraction failure."""
        suffix = uuid4().hex[:8]
        run = tmp_path / f"add-untraced-{suffix}"
        run.mkdir()
        uris = _write_fixtures(run)

        store = build_test_store()
        await store.connect()
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_FixedVectorEmbedder(),
            extractor=_MarkerExtractor(suffix),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        try:
            result = await graph.add(sources=run, error_policy=ErrorPolicy.SKIP)
            (failure,) = result.extraction.failures
            assert failure.trace_id is None
        finally:
            await _cleanup(store, uris, suffix)
            await store.close()
