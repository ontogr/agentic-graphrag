---
title: agrag.ingestion.stats.storage.StorageStats
sidebar_label: StorageStats
---

# `agrag.ingestion.stats.storage.StorageStats` \{#agrag-ingestion-stats-storage-StorageStats}

Bases: <code>BaseModel</code>

Storage-write-stage results.

**Attributes:**

- [**nodes_written**](#agrag-ingestion-stats-storage-StorageStats-nodes_written) (<code>int</code>) – Chunk, Entity and Claim nodes together, one aggregate
  count rather than a sub-count per kind, so there is one natural
  accounting point. `claims_written` gives the Claim share.
- [**relationships_written**](#agrag-ingestion-stats-storage-StorageStats-relationships_written) (<code>int</code>) – Domain Relation, MENTIONED_IN, HAS_CLAIM and
  CLAIM_ABOUT edges together.
- [**claims_written**](#agrag-ingestion-stats-storage-StorageStats-claims_written) (<code>int</code>) – Claim nodes written.
- [**failures**](#agrag-ingestion-stats-storage-StorageStats-failures) (<code>list\[[StageFailure](../../../common/data_models/stage_failure/StageFailure.md)\]</code>) – Isolated graph-write failures are reported per record and
  capped per call. Conversion, embedding, vector-store, and other
  non-isolatable graph failures can use one stage-level failure.
  The counts include only records that landed.
- [**failures_total**](#agrag-ingestion-stats-storage-StorageStats-failures_total) (<code>int</code>) – Failures recorded before capping.
- [**failures_truncated**](#agrag-ingestion-stats-storage-StorageStats-failures_truncated) (<code>bool</code>) – Whether `failures` was cut to the cap.

## `claims_written` \{#agrag-ingestion-stats-storage-StorageStats-claims_written}

```python
claims_written: int = 0
```

## `failures` \{#agrag-ingestion-stats-storage-StorageStats-failures}

```python
failures: list[StageFailure] = Field(default_factory=list)
```

## `failures_total` \{#agrag-ingestion-stats-storage-StorageStats-failures_total}

```python
failures_total: int = 0
```

## `failures_truncated` \{#agrag-ingestion-stats-storage-StorageStats-failures_truncated}

```python
failures_truncated: bool = False
```

## `nodes_written` \{#agrag-ingestion-stats-storage-StorageStats-nodes_written}

```python
nodes_written: int = 0
```

## `relationships_written` \{#agrag-ingestion-stats-storage-StorageStats-relationships_written}

```python
relationships_written: int = 0
```
