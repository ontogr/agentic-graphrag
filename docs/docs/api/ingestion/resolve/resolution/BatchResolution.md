---
title: agrag.ingestion.resolve.resolution.BatchResolution
sidebar_label: BatchResolution
---

# `agrag.ingestion.resolve.resolution.BatchResolution` \{#agrag-ingestion-resolve-resolution-BatchResolution}

```python
BatchResolution(exact_matches:dict[int, Entity], groups:list[ResolutionGroup], result:ResolutionResult | None, persisted_ids:dict[int, UUID] = dict(), candidate_entities:dict[UUID, Entity] = dict(), failures:list[StageFailure] = list(), unresolved_indices:set[int] = set()) -> None
```

The outcome of resolving one batch of mentions.

**Attributes:**

- [**exact_matches**](#agrag-ingestion-resolve-resolution-BatchResolution-exact_matches) (<code>dict\[int, [Entity](../../../common/data_models/entity/Entity-ref.md)\]</code>) – Mention index to the persisted entity it matches by
  merge key.
- [**groups**](#agrag-ingestion-resolve-resolution-BatchResolution-groups) (<code>list\[[ResolutionGroup](../resolver/ResolutionGroup.md)\]</code>) – Mentions that share one raw entity.
- [**result**](#agrag-ingestion-resolve-resolution-BatchResolution-result) (<code>[ResolutionResult](../resolver/ResolutionResult.md) | None</code>) – Always None: no resolver pass runs on write.
- [**persisted_ids**](#agrag-ingestion-resolve-resolution-BatchResolution-persisted_ids) (<code>dict\[int, UUID\]</code>) – Always empty: no candidates are read on write.
- [**candidate_entities**](#agrag-ingestion-resolve-resolution-BatchResolution-candidate_entities) (<code>dict\[UUID, [Entity](../../../common/data_models/entity/Entity-ref.md)\]</code>) – Always empty: no candidates are read on write.
- [**failures**](#agrag-ingestion-resolve-resolution-BatchResolution-failures) (<code>list\[[StageFailure](../../../common/data_models/stage_failure/StageFailure.md)\]</code>) – Always empty: no candidates are read on write.
- [**unresolved_indices**](#agrag-ingestion-resolve-resolution-BatchResolution-unresolved_indices) (<code>set\[int\]</code>) – Always empty: no candidates are read on write.

## `candidate_entities` \{#agrag-ingestion-resolve-resolution-BatchResolution-candidate_entities}

```python
candidate_entities: dict[UUID, Entity] = field(default_factory=dict)
```

## `exact_matches` \{#agrag-ingestion-resolve-resolution-BatchResolution-exact_matches}

```python
exact_matches: dict[int, Entity]
```

## `failures` \{#agrag-ingestion-resolve-resolution-BatchResolution-failures}

```python
failures: list[StageFailure] = field(default_factory=list)
```

## `groups` \{#agrag-ingestion-resolve-resolution-BatchResolution-groups}

```python
groups: list[ResolutionGroup]
```

## `persisted_ids` \{#agrag-ingestion-resolve-resolution-BatchResolution-persisted_ids}

```python
persisted_ids: dict[int, UUID] = field(default_factory=dict)
```

## `result` \{#agrag-ingestion-resolve-resolution-BatchResolution-result}

```python
result: ResolutionResult | None
```

## `unresolved_indices` \{#agrag-ingestion-resolve-resolution-BatchResolution-unresolved_indices}

```python
unresolved_indices: set[int] = field(default_factory=set)
```
