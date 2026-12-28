---
title: agrag.ingestion.stats
sidebar_label: stats
---

# `agrag.ingestion.stats` \{#agrag-ingestion-stats}

Per-stage observability types for the ingestion pipeline.

One class per module under this package; this init re-exports them so
`from agrag.ingestion.stats import ExtractionStats` keeps working.
`StageFailure`/`CappedFailures`/`cap_failures`/`MAX_FAILURES_PER_STAGE`
live in `agrag.common.data_models.stage_failure` -- a shared model used
outside the ingestion pipeline too -- and are not re-exported here.

**Modules:**

- [**chunking**](chunking/index.md) – Chunking-stage stats.
- [**dropped**](../../common/data_models/dropped/index.md) – Ingestion imports for shared dropped-count models and aggregation.
- [**extraction**](extraction/index.md) – Extraction-stage stats.
- [**ingest**](ingest/index.md) – Ingestion-stage stats.
- [**merge**](merge/index.md) – Merge-stage stats.
- [**resolution**](resolution/index.md) – Resolution-stage stats.
- [**storage**](storage/index.md) – Storage-write-stage stats.

**Classes:**

- [**ChunkingStats**](chunking/ChunkingStats.md) – Chunking-stage results.
- [**DroppedCount**](../../common/data_models/dropped/DroppedCount.md) – Count items removed by one rule for one label.
- [**ExtractionReport**](../../common/data_models/dropped/ExtractionReport.md) – Counts of extracted items saved or removed.
- [**ExtractionStats**](extraction/ExtractionStats.md) – Extraction-stage results.
- [**IngestStats**](ingest/IngestStats.md) – Ingestion-stage results.
- [**MergeStats**](merge/MergeStats.md) – Merge-stage results.
- [**ResolutionStats**](resolution/ResolutionStats.md) – Resolution-stage results.
- [**StorageStats**](storage/StorageStats.md) – Storage-write-stage results.
