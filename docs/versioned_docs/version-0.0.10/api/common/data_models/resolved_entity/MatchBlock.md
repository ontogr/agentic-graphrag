---
title: agrag.common.data_models.resolved_entity.MatchBlock
sidebar_label: MatchBlock
---

# `agrag.common.data_models.resolved_entity.MatchBlock` \{#agrag-common-data_models-resolved_entity-MatchBlock}

Bases: <code>BaseModel</code>

A stored refusal to join two entities.

**Attributes:**

- [**match_id**](#agrag-common-data_models-resolved_entity-MatchBlock-match_id) (<code>UUID</code>) – The block's stable id.
- [**entity_a_id**](#agrag-common-data_models-resolved_entity-MatchBlock-entity_a_id) (<code>UUID</code>) – The endpoint with the lower id.
- [**entity_b_id**](#agrag-common-data_models-resolved_entity-MatchBlock-entity_b_id) (<code>UUID</code>) – The endpoint with the higher id.
- [**source**](#agrag-common-data_models-resolved_entity-MatchBlock-source) (<code>[BlockSource](BlockSource.md)</code>) – Whether a user or the model created the block.
- [**reason**](#agrag-common-data_models-resolved_entity-MatchBlock-reason) (<code>str | None</code>) – Optional explanation stored with the block.
- [**created_at**](#agrag-common-data_models-resolved_entity-MatchBlock-created_at) (<code>datetime</code>) – When the block was created.

## `created_at` \{#agrag-common-data_models-resolved_entity-MatchBlock-created_at}

```python
created_at: datetime
```

## `entity_a_id` \{#agrag-common-data_models-resolved_entity-MatchBlock-entity_a_id}

```python
entity_a_id: UUID
```

## `entity_b_id` \{#agrag-common-data_models-resolved_entity-MatchBlock-entity_b_id}

```python
entity_b_id: UUID
```

## `match_id` \{#agrag-common-data_models-resolved_entity-MatchBlock-match_id}

```python
match_id: UUID
```

## `reason` \{#agrag-common-data_models-resolved_entity-MatchBlock-reason}

```python
reason: str | None
```

## `source` \{#agrag-common-data_models-resolved_entity-MatchBlock-source}

```python
source: BlockSource
```
