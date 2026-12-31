---
title: agrag.common.data_models.dropped.ExtractionReport
sidebar_label: ExtractionReport
---

# `agrag.common.data_models.dropped.ExtractionReport` \{#agrag-common-data_models-dropped-ExtractionReport}

Bases: <code>BaseModel</code>

Counts of extracted items saved or removed.

The counts are of extracted items, not graph nodes or edges, and cannot
include anything a model left out of its output.

**Attributes:**

- [**entities_saved**](#agrag-common-data_models-dropped-ExtractionReport-entities_saved) (<code>int</code>) – Extracted entities that were kept.
- [**relations_saved**](#agrag-common-data_models-dropped-ExtractionReport-relations_saved) (<code>int</code>) – Extracted relations that were kept.
- [**entities_removed**](#agrag-common-data_models-dropped-ExtractionReport-entities_removed) (<code>int</code>) – Extracted entities that were dropped.
- [**relations_removed**](#agrag-common-data_models-dropped-ExtractionReport-relations_removed) (<code>int</code>) – Extracted relations that were dropped.
- [**removed_by_reason**](#agrag-common-data_models-dropped-ExtractionReport-removed_by_reason) (<code>dict\[[DroppedReason](DroppedReason.md), int\]</code>) – Dropped counts by reason across every kind.
- [**top_removed_labels**](#agrag-common-data_models-dropped-ExtractionReport-top_removed_labels) (<code>dict\[str, int\]</code>) – The five labels with the most dropped entities and
  relations, most common first.

**Functions:**

- [**build**](#agrag-common-data_models-dropped-ExtractionReport-build) – Build a report from saved counts and dropped counts.

## `build` \{#agrag-common-data_models-dropped-ExtractionReport-build}

```python
build(entities_saved:int, relations_saved:int, dropped:Sequence[DroppedCount]) -> ExtractionReport
```

Build a report from saved counts and dropped counts.

**Parameters:**

- **entities_saved** (<code>int</code>) – Extracted entities that were kept.
- **relations_saved** (<code>int</code>) – Extracted relations that were kept.
- **dropped** (<code>Sequence\[[DroppedCount](DroppedCount.md)\]</code>) – Counts removed during extraction and merge.

**Returns:**

- <code>ExtractionReport</code> – The summarized report.

## `entities_removed` \{#agrag-common-data_models-dropped-ExtractionReport-entities_removed}

```python
entities_removed: int
```

## `entities_saved` \{#agrag-common-data_models-dropped-ExtractionReport-entities_saved}

```python
entities_saved: int
```

## `relations_removed` \{#agrag-common-data_models-dropped-ExtractionReport-relations_removed}

```python
relations_removed: int
```

## `relations_saved` \{#agrag-common-data_models-dropped-ExtractionReport-relations_saved}

```python
relations_saved: int
```

## `removed_by_reason` \{#agrag-common-data_models-dropped-ExtractionReport-removed_by_reason}

```python
removed_by_reason: dict[DroppedReason, int]
```

## `top_removed_labels` \{#agrag-common-data_models-dropped-ExtractionReport-top_removed_labels}

```python
top_removed_labels: dict[str, int]
```
