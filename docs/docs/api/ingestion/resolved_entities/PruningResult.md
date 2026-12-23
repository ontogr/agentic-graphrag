---
title: agrag.ingestion.resolved_entities.PruningResult
sidebar_label: PruningResult
---

# `agrag.ingestion.resolved_entities.PruningResult` \{#agrag-ingestion-resolved_entities-PruningResult}

Bases: <code>BaseModel</code>

Ids removed by deletion-triggered pruning, and the groups left to rebuild.

**Attributes:**

- [**removed_entity_ids**](#agrag-ingestion-resolved_entities-PruningResult-removed_entity_ids) (<code>list\[UUID\]</code>) – The entities that were deleted.
- [**removed_resolved_entity_ids**](#agrag-ingestion-resolved_entities-PruningResult-removed_resolved_entity_ids) (<code>list\[UUID\]</code>) – The groups that lost every member.
- [**seed_ids**](#agrag-ingestion-resolved_entities-PruningResult-seed_ids) (<code>list\[UUID\]</code>) – The remaining members of the groups the deleted entities
  belonged to. The caller rebuilds those groups.

## `removed_entity_ids` \{#agrag-ingestion-resolved_entities-PruningResult-removed_entity_ids}

```python
removed_entity_ids: list[UUID]
```

## `removed_resolved_entity_ids` \{#agrag-ingestion-resolved_entities-PruningResult-removed_resolved_entity_ids}

```python
removed_resolved_entity_ids: list[UUID]
```

## `seed_ids` \{#agrag-ingestion-resolved_entities-PruningResult-seed_ids}

```python
seed_ids: list[UUID]
```
