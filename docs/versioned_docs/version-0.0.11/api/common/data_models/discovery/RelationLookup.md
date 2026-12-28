---
title: agrag.common.data_models.discovery.RelationLookup
sidebar_label: RelationLookup
---

# `agrag.common.data_models.discovery.RelationLookup` \{#agrag-common-data_models-discovery-RelationLookup}

Bases: <code>BaseModel</code>

The stored relations that fit given ends, types or ids. They are not ranked.

**Attributes:**

- [**status**](#agrag-common-data_models-discovery-RelationLookup-status) (<code>[DiscoveryStatus](DiscoveryStatus.md)</code>) – The outcome. An entity outside the scope is `unavailable`.
- [**relations**](#agrag-common-data_models-discovery-RelationLookup-relations) (<code>list\[[DiscoveredRelation](DiscoveredRelation.md)\]</code>) – The relations that fit, ordered by id. All of them unless the call
  set a limit.
- [**total**](#agrag-common-data_models-discovery-RelationLookup-total) (<code>int</code>) – The number of relations that fit.
- [**next_cursor**](#agrag-common-data_models-discovery-RelationLookup-next_cursor) (<code>str | None</code>) – Continues after these relations, or None when none follow.
- [**detail**](#agrag-common-data_models-discovery-RelationLookup-detail) (<code>str | None</code>) – Why nothing was looked up, or None.

## `detail` \{#agrag-common-data_models-discovery-RelationLookup-detail}

```python
detail: str | None = None
```

## `next_cursor` \{#agrag-common-data_models-discovery-RelationLookup-next_cursor}

```python
next_cursor: str | None = None
```

## `relations` \{#agrag-common-data_models-discovery-RelationLookup-relations}

```python
relations: list[DiscoveredRelation] = Field(default_factory=list)
```

## `status` \{#agrag-common-data_models-discovery-RelationLookup-status}

```python
status: DiscoveryStatus
```

## `total` \{#agrag-common-data_models-discovery-RelationLookup-total}

```python
total: int = 0
```
