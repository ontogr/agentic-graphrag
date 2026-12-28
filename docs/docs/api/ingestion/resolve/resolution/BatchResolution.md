---
title: agrag.ingestion.resolve.resolution.BatchResolution
sidebar_label: BatchResolution
---

# `agrag.ingestion.resolve.resolution.BatchResolution` \{#agrag-ingestion-resolve-resolution-BatchResolution}

```python
BatchResolution(exact_matches:dict[int, Entity], groups:list[ResolutionGroup]) -> None
```

The outcome of resolving one batch of mentions.

**Attributes:**

- [**exact_matches**](#agrag-ingestion-resolve-resolution-BatchResolution-exact_matches) (<code>dict\[int, [Entity](../../../common/data_models/entity/Entity-ref.md)\]</code>) – Mention index to the persisted entity it matches by
  merge key.
- [**groups**](#agrag-ingestion-resolve-resolution-BatchResolution-groups) (<code>list\[[ResolutionGroup](../exact_groups/ResolutionGroup.md)\]</code>) – Mentions that share one raw entity.

## `exact_matches` \{#agrag-ingestion-resolve-resolution-BatchResolution-exact_matches}

```python
exact_matches: dict[int, Entity]
```

## `groups` \{#agrag-ingestion-resolve-resolution-BatchResolution-groups}

```python
groups: list[ResolutionGroup]
```
