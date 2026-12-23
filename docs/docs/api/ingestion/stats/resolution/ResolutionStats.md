---
title: agrag.ingestion.stats.resolution.ResolutionStats
sidebar_label: ResolutionStats
---

# `agrag.ingestion.stats.resolution.ResolutionStats` \{#agrag-ingestion-stats-resolution-ResolutionStats}

Bases: <code>BaseModel</code>

Resolution-stage results.

**Attributes:**

- [**exact_match_hits**](#agrag-ingestion-stats-resolution-ResolutionStats-exact_match_hits) (<code>int</code>) – Mentions that matched an already-persisted
  entity via the global exact-match tier.
- [**in_batch_groups**](#agrag-ingestion-stats-resolution-ResolutionStats-in_batch_groups) (<code>int</code>) – Groups of two or more mentions from this batch that
  share a label, a normalized name and a passage. Unmatched mentions
  are not groups.

## `exact_match_hits` \{#agrag-ingestion-stats-resolution-ResolutionStats-exact_match_hits}

```python
exact_match_hits: int = 0
```

## `in_batch_groups` \{#agrag-ingestion-stats-resolution-ResolutionStats-in_batch_groups}

```python
in_batch_groups: int = 0
```
