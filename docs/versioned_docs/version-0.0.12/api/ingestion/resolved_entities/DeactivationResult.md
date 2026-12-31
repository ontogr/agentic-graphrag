---
title: agrag.ingestion.resolved_entities.DeactivationResult
sidebar_label: DeactivationResult
---

# `agrag.ingestion.resolved_entities.DeactivationResult` \{#agrag-ingestion-resolved_entities-DeactivationResult}

Bases: <code>BaseModel</code>

Resolved entities created after a match correction.

`still_connected_pairs` lists endpoint pairs that remain joined through
other active matches after the deactivation.

**Attributes:**

- [**resolved_entities**](#agrag-ingestion-resolved_entities-DeactivationResult-resolved_entities) (<code>list\[[ResolvedEntity](../../common/data_models/resolved_entity/ResolvedEntity.md)\]</code>) –
- [**still_connected_pairs**](#agrag-ingestion-resolved_entities-DeactivationResult-still_connected_pairs) (<code>list\[tuple\[UUID, UUID\]\]</code>) –

## `resolved_entities` \{#agrag-ingestion-resolved_entities-DeactivationResult-resolved_entities}

```python
resolved_entities: list[ResolvedEntity]
```

## `still_connected_pairs` \{#agrag-ingestion-resolved_entities-DeactivationResult-still_connected_pairs}

```python
still_connected_pairs: list[tuple[UUID, UUID]] = Field(default_factory=list)
```
