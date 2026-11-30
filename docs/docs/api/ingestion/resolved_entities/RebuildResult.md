---
title: agrag.ingestion.resolved_entities.RebuildResult
sidebar_label: RebuildResult
---

# `agrag.ingestion.resolved_entities.RebuildResult` \{#agrag-ingestion-resolved_entities-RebuildResult}

Bases: <code>BaseModel</code>

Derived entities created and match decisions that were refused.

**Attributes:**

- [**refused_decisions**](#agrag-ingestion-resolved_entities-RebuildResult-refused_decisions) (<code>list\[[MatchDecision](MatchDecision.md)\]</code>) –
- [**removed_entity_ids**](#agrag-ingestion-resolved_entities-RebuildResult-removed_entity_ids) (<code>list\[UUID\]</code>) –
- [**resolved_entities**](#agrag-ingestion-resolved_entities-RebuildResult-resolved_entities) (<code>list\[[ResolvedEntity](../../common/data_models/resolved_entity/ResolvedEntity.md)\]</code>) –

## `refused_decisions` \{#agrag-ingestion-resolved_entities-RebuildResult-refused_decisions}

```python
refused_decisions: list[MatchDecision] = Field(default_factory=list)
```

## `removed_entity_ids` \{#agrag-ingestion-resolved_entities-RebuildResult-removed_entity_ids}

```python
removed_entity_ids: list[UUID] = Field(default_factory=list)
```

## `resolved_entities` \{#agrag-ingestion-resolved_entities-RebuildResult-resolved_entities}

```python
resolved_entities: list[ResolvedEntity] = Field(default_factory=list)
```
