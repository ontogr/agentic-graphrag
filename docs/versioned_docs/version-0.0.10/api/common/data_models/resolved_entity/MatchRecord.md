---
title: agrag.common.data_models.resolved_entity.MatchRecord
sidebar_label: MatchRecord
---

# `agrag.common.data_models.resolved_entity.MatchRecord` \{#agrag-common-data_models-resolved_entity-MatchRecord}

Bases: <code>BaseModel</code>

A stored match decision between two entities.

**Attributes:**

- [**match_id**](#agrag-common-data_models-resolved_entity-MatchRecord-match_id) (<code>UUID</code>) – The match edge's id.
- [**entity_a_id**](#agrag-common-data_models-resolved_entity-MatchRecord-entity_a_id) (<code>UUID</code>) – The endpoint with the lower id.
- [**entity_b_id**](#agrag-common-data_models-resolved_entity-MatchRecord-entity_b_id) (<code>UUID</code>) – The endpoint with the higher id.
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

## `entity_a_id` \{#agrag-common-data_models-resolved_entity-MatchRecord-entity_a_id}

```python
entity_a_id: UUID
```

## `entity_b_id` \{#agrag-common-data_models-resolved_entity-MatchRecord-entity_b_id}

```python
entity_b_id: UUID
```

## `match_id` \{#agrag-common-data_models-resolved_entity-MatchRecord-match_id}

```python
match_id: UUID
```

## `score` \{#agrag-common-data_models-resolved_entity-MatchRecord-score}

```python
score: float | None
```
