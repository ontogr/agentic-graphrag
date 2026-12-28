---
title: agrag.ingestion.resolve.exact_groups.ResolutionGroup
sidebar_label: ResolutionGroup
---

# `agrag.ingestion.resolve.exact_groups.ResolutionGroup` \{#agrag-ingestion-resolve-exact_groups-ResolutionGroup}

Bases: <code>BaseModel</code>

One set of ExtractedEntity indices that are the same entity.

**Attributes:**

- [**entity_indices**](#agrag-ingestion-resolve-exact_groups-ResolutionGroup-entity_indices) (<code>list\[int\]</code>) – Indices into the mention list the grouping read.
  A group of one means no other mention joins that entity.

## `entity_indices` \{#agrag-ingestion-resolve-exact_groups-ResolutionGroup-entity_indices}

```python
entity_indices: list[int]
```
