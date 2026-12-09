"""Graph.add()'s result type."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field, computed_field

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.dropped import ExtractionReport
from agrag.ingestion.reports.escalation_report import EscalationReport
from agrag.ingestion.stats import (
    ChunkingStats,
    ExtractionStats,
    IngestStats,
    MergeStats,
    ResolutionStats,
    StorageStats,
)


def report_for(results: Sequence[AddResult]) -> ExtractionReport:
    """Summarize saved and dropped extraction counts across results.

    Args:
        results: The add results to summarize.

    Returns:
        The combined extraction report.
    """
    entities_saved = sum(result.extraction.entities_extracted for result in results)
    relations_extracted = sum(
        result.extraction.relations_extracted for result in results
    )
    relations_dropped = sum(
        item.count
        for result in results
        for item in result.merge.dropped
        if item.kind == "relation"
    )
    dropped = [
        item
        for result in results
        for item in (*result.extraction.dropped, *result.merge.dropped)
    ]
    return ExtractionReport.build(
        entities_saved=entities_saved,
        relations_saved=relations_extracted - relations_dropped,
        dropped=dropped,
    )


class AddResult(BaseModel):
    """Return type of Graph.add(). One summary per pipeline stage.

    Attributes:
        ingestion: Ingestion-stage results.
        chunking: The chunker each document got and the chunks it made.
        extraction: Extractor output across every chunk this call
            processed.
        escalation: How many chunks the LLM extractor read, how many the
            budget left to the first extractor, how many escalations failed,
            and the wall time of each phase. Only the chunk count and the
            first-phase time are set when the graph has no LLM extractor.
        resolution: Resolution's match counts and resolver batch progress.
        merge: What merge mechanics did with resolution's groups.
        storage: What made it to GraphStore, and what didn't.
        chunks: Every Chunk this call produced. Empty unless
            return_chunks=True — holding full chunk text for a large
            corpus is a real memory cost most callers don't need paid
            for.
        refused_matches: Confirmed matches the admission check refused
            because they would join a blocked pair or numbers that differ.
    """

    ingestion: IngestStats = Field(default_factory=IngestStats)
    chunking: ChunkingStats = Field(default_factory=ChunkingStats)
    extraction: ExtractionStats = Field(default_factory=ExtractionStats)
    escalation: EscalationReport = Field(default_factory=EscalationReport)
    resolution: ResolutionStats = Field(default_factory=ResolutionStats)
    merge: MergeStats = Field(default_factory=MergeStats)
    storage: StorageStats = Field(default_factory=StorageStats)
    chunks: list[Chunk] = Field(default_factory=list)
    refused_matches: int = 0

    @computed_field
    @property
    def report(self) -> ExtractionReport:
        """Saved and dropped extraction counts for this result."""
        return report_for([self])
