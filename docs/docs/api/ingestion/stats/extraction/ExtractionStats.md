---
title: agrag.ingestion.stats.extraction.ExtractionStats
sidebar_label: ExtractionStats
---

# `agrag.ingestion.stats.extraction.ExtractionStats` \{#agrag-ingestion-stats-extraction-ExtractionStats}

Bases: <code>BaseModel</code>

Extraction-stage results.

**Attributes:**

- [**chunks_processed**](#agrag-ingestion-stats-extraction-ExtractionStats-chunks_processed) (<code>int</code>) – Chunks the stage processed.
- [**entities_extracted**](#agrag-ingestion-stats-extraction-ExtractionStats-entities_extracted) (<code>int</code>) – Entities the extractor returned.
- [**relations_extracted**](#agrag-ingestion-stats-extraction-ExtractionStats-relations_extracted) (<code>int</code>) – Relations the extractor returned.
- [**claims_extracted**](#agrag-ingestion-stats-extraction-ExtractionStats-claims_extracted) (<code>int</code>) – Claims the extractor returned.
- [**dropped**](#agrag-ingestion-stats-extraction-ExtractionStats-dropped) (<code>list\[[DroppedCount](../../../common/data_models/dropped/DroppedCount.md)\]</code>) – Extractor discards counted by kind, label and reason.
- [**failures**](#agrag-ingestion-stats-extraction-ExtractionStats-failures) (<code>list\[[StageFailure](../../../common/data_models/stage_failure/StageFailure.md)\]</code>) – Per-item failures, capped per call.
- [**failures_total**](#agrag-ingestion-stats-extraction-ExtractionStats-failures_total) (<code>int</code>) – Failures recorded before capping.
- [**failures_truncated**](#agrag-ingestion-stats-extraction-ExtractionStats-failures_truncated) (<code>bool</code>) – Whether `failures` was cut to the cap.

## `chunks_processed` \{#agrag-ingestion-stats-extraction-ExtractionStats-chunks_processed}

```python
chunks_processed: int = 0
```

## `claims_extracted` \{#agrag-ingestion-stats-extraction-ExtractionStats-claims_extracted}

```python
claims_extracted: int = 0
```

## `dropped` \{#agrag-ingestion-stats-extraction-ExtractionStats-dropped}

```python
dropped: list[DroppedCount] = Field(default_factory=list)
```

## `entities_extracted` \{#agrag-ingestion-stats-extraction-ExtractionStats-entities_extracted}

```python
entities_extracted: int = 0
```

## `failures` \{#agrag-ingestion-stats-extraction-ExtractionStats-failures}

```python
failures: list[StageFailure] = Field(default_factory=list)
```

## `failures_total` \{#agrag-ingestion-stats-extraction-ExtractionStats-failures_total}

```python
failures_total: int = 0
```

## `failures_truncated` \{#agrag-ingestion-stats-extraction-ExtractionStats-failures_truncated}

```python
failures_truncated: bool = False
```

## `relations_extracted` \{#agrag-ingestion-stats-extraction-ExtractionStats-relations_extracted}

```python
relations_extracted: int = 0
```
