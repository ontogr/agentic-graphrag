"""Tests for bounded telemetry reads during entity resolution."""

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.ingestion.resolve.resolution import resolve_batch
from agrag.loaders.types import ErrorPolicy


class _StableVectorEmbedder:
    """Return stable vectors for the resolver's fuzzy comparison."""

    async def embed_one(self, text: str) -> list[float]:
        """Return one fixed vector."""
        return [0.1, 0.2]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one fixed vector per text."""
        return [[0.1, 0.2] for _ in texts]


def _mention(text: str) -> ExtractedEntity:
    """Build a mention for resolution-read tests."""
    return ExtractedEntity(
        chunk_id=uuid4(), label="Person", text=text, char_start=0, char_end=len(text)
    )


def _node(entity_id: object, name: str) -> dict[str, object]:
    """Build the node payload a merge-key read returns."""
    return {
        "id": str(entity_id),
        "name": name,
        "merge_key": f"Person:{name.lower()}",
        "merge_count": 1,
        "source_chunk_ids": [],
        "created_at": "2020-01-01T00:00:00+00:00",
    }


class TestResolveBatchTelemetryRead:
    """Stored blocks affect resolution even when tracing is disabled."""

    @pytest.mark.parametrize("blocked", [True, False])
    async def test_stored_decisions_apply_only_to_candidate_pairs(
        self, blocked: bool
    ) -> None:
        """A block prevents a fuzzy match. Only relevant matches count in the trace."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        first_id, second_id = uuid4(), uuid4()
        store = AsyncMock()
        store.execute_read.side_effect = [
            [
                {"n": _node(first_id, "Ada Lovelace")},
                {"n": _node(second_id, "Lovelace Ada")},
            ],
            [
                {
                    "entity_a_id": str(first_id),
                    "entity_b_id": str(second_id),
                    "kind": "block" if blocked else "match",
                },
                {"entity_a_id": str(first_id), "entity_b_id": str(uuid4())},
            ],
        ]

        with patch(
            "agrag.ingestion.resolve.candidate_source.vector_search",
            new=AsyncMock(return_value=[]),
        ):
            batch = await resolve_batch(
                [_mention("Ada Lovelace"), _mention("Lovelace Ada")],
                graph_store=store,
                embedder=_StableVectorEmbedder(),
                entity_labels=["Person"],
                tracer=None if blocked else provider.get_tracer(__name__),
                error_policy=ErrorPolicy.RAISE,
            )

        assert batch.result is not None
        groups = sorted(sorted(group.entity_indices) for group in batch.result.groups)
        if blocked:
            assert groups == [[0], [1]]
        else:
            assert groups == [[0, 1]]
            assert any(
                (span.attributes or {}).get("agrag.already_decided_pairs") == 1
                for span in exporter.get_finished_spans()
            )

    @pytest.mark.parametrize("error_policy", [ErrorPolicy.SKIP, ErrorPolicy.RAISE])
    async def test_traces_failure_and_keeps_candidate_comparisons(
        self, error_policy: ErrorPolicy
    ) -> None:
        """Telemetry failure is traced without entering ingestion failures."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        first_id, second_id = uuid4(), uuid4()
        store = AsyncMock()
        store.execute_read.side_effect = [
            [
                {"n": _node(first_id, "Ada")},
                {"n": _node(second_id, "Ada Lovelace")},
            ],
            RuntimeError("telemetry read unavailable"),
        ]

        with patch(
            "agrag.ingestion.resolve.candidate_source.vector_search",
            new=AsyncMock(return_value=[]),
        ):
            batch = await resolve_batch(
                [_mention("Ada"), _mention("Ada Lovelace")],
                graph_store=store,
                embedder=_StableVectorEmbedder(),
                entity_labels=["Person"],
                tracer=provider.get_tracer(__name__),
                error_policy=error_policy,
            )

        assert batch.result is not None
        assert sorted(sorted(g.entity_indices) for g in batch.result.groups) == [
            [0],
            [1],
        ]
        assert batch.unresolved_indices == set()
        assert batch.failures == []
        diagnostic = next(
            span
            for span in exporter.get_finished_spans()
            if span.name == "agrag.resolution.decided_pairs"
        )
        assert any(
            event.name == "exception"
            and (event.attributes or {}).get("exception.message")
            == "telemetry read unavailable"
            for event in diagnostic.events
        )
