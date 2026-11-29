---
title: agrag.common.data_models.resolved_entity.MatchBlock
sidebar_label: MatchBlock
---

# `agrag.common.data_models.resolved_entity.MatchBlock` \{#agrag-common-data_models-resolved_entity-MatchBlock}

Bases: <code>BaseModel</code>

A stored refusal to join two entities.

**Attributes:**

- [**id**](#agrag-common-data_models-resolved_entity-MatchBlock-id) (<code>UUID</code>) – The block's stable id.
- [**first_entity_id**](#agrag-common-data_models-resolved_entity-MatchBlock-first_entity_id) (<code>UUID</code>) – The endpoint with the lower id.
- [**second_entity_id**](#agrag-common-data_models-resolved_entity-MatchBlock-second_entity_id) (<code>UUID</code>) – The endpoint with the higher id.
- [**source**](#agrag-common-data_models-resolved_entity-MatchBlock-source) (<code>[BlockSource](BlockSource.md)</code>) – Whether a user or the model created the block.
- [**reason**](#agrag-common-data_models-resolved_entity-MatchBlock-reason) (<code>str | None</code>) – Optional explanation stored with the block.
- [**created_at**](#agrag-common-data_models-resolved_entity-MatchBlock-created_at) (<code>datetime</code>) – When the block was created.

## `created_at` \{#agrag-common-data_models-resolved_entity-MatchBlock-created_at}

```python
created_at: datetime
```

## `first_entity_id` \{#agrag-common-data_models-resolved_entity-MatchBlock-first_entity_id}

```python
first_entity_id: UUID
```

## `id` \{#agrag-common-data_models-resolved_entity-MatchBlock-id}

```python
id: UUID
```

## `reason` \{#agrag-common-data_models-resolved_entity-MatchBlock-reason}

```python
reason: str | None
```

## `second_entity_id` \{#agrag-common-data_models-resolved_entity-MatchBlock-second_entity_id}

```python
second_entity_id: UUID
```

## `source` \{#agrag-common-data_models-resolved_entity-MatchBlock-source}

```python
source: BlockSource
```
