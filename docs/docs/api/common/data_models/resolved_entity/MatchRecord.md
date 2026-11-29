---
title: agrag.common.data_models.resolved_entity.MatchRecord
sidebar_label: MatchRecord
---

# `agrag.common.data_models.resolved_entity.MatchRecord` \{#agrag-common-data_models-resolved_entity-MatchRecord}

Bases: <code>BaseModel</code>

A stored match decision between two entities.

**Attributes:**

- [**id**](#agrag-common-data_models-resolved_entity-MatchRecord-id) (<code>UUID</code>) – The match edge's id.
- [**first_entity_id**](#agrag-common-data_models-resolved_entity-MatchRecord-first_entity_id) (<code>UUID</code>) – The endpoint with the lower id.
- [**second_entity_id**](#agrag-common-data_models-resolved_entity-MatchRecord-second_entity_id) (<code>UUID</code>) – The endpoint with the higher id.
- [**active**](#agrag-common-data_models-resolved_entity-MatchRecord-active) (<code>bool</code>) – Whether the match is currently in force.
- [**comparator**](#agrag-common-data_models-resolved_entity-MatchRecord-comparator) (<code>str</code>) – Name of the comparator that confirmed the match.
- [**score**](#agrag-common-data_models-resolved_entity-MatchRecord-score) (<code>float | None</code>) – Comparator score, when one was reported.
- [**decided_at**](#agrag-common-data_models-resolved_entity-MatchRecord-decided_at) (<code>datetime</code>) – When the match was decided.

## `active` \{#agrag-common-data_models-resolved_entity-MatchRecord-active}

```python
active: bool
```

## `comparator` \{#agrag-common-data_models-resolved_entity-MatchRecord-comparator}

```python
comparator: str
```

## `decided_at` \{#agrag-common-data_models-resolved_entity-MatchRecord-decided_at}

```python
decided_at: datetime
```

## `first_entity_id` \{#agrag-common-data_models-resolved_entity-MatchRecord-first_entity_id}

```python
first_entity_id: UUID
```

## `id` \{#agrag-common-data_models-resolved_entity-MatchRecord-id}

```python
id: UUID
```

## `score` \{#agrag-common-data_models-resolved_entity-MatchRecord-score}

```python
score: float | None
```

## `second_entity_id` \{#agrag-common-data_models-resolved_entity-MatchRecord-second_entity_id}

```python
second_entity_id: UUID
```
