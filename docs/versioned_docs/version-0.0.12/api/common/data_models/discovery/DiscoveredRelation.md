---
title: agrag.common.data_models.discovery.DiscoveredRelation
sidebar_label: DiscoveredRelation
---

# `agrag.common.data_models.discovery.DiscoveredRelation` \{#agrag-common-data_models-discovery-DiscoveredRelation}

Bases: <code>BaseModel</code>

One stored relation that a current passage in scope states.

**Attributes:**

- [**relation_id**](#agrag-common-data_models-discovery-DiscoveredRelation-relation_id) (<code>str</code>) – The id of the stored relation. Relations that repeat a fact
  in another passage keep their own ids.
- [**mirror_id**](#agrag-common-data_models-discovery-DiscoveredRelation-mirror_id) (<code>str | None</code>) – The id of the stored relation that says the same in the other
  direction, or None. A symmetric relation can be stored once each way.
  Both ids name this record when every other stored field agrees.
- [**relation_type**](#agrag-common-data_models-discovery-DiscoveredRelation-relation_type) (<code>str</code>) – The schema type.
- [**meaning**](#agrag-common-data_models-discovery-DiscoveredRelation-meaning) (<code>str</code>) – The type's description in the schema.
- [**symmetric**](#agrag-common-data_models-discovery-DiscoveredRelation-symmetric) (<code>bool</code>) – Whether the relation holds in both directions.
- [**source**](#agrag-common-data_models-discovery-DiscoveredRelation-source) (<code>[RelationEndpoint](RelationEndpoint.md)</code>) – The stored start of the relation.
- [**target**](#agrag-common-data_models-discovery-DiscoveredRelation-target) (<code>[RelationEndpoint](RelationEndpoint.md)</code>) – The stored end of the relation.
- [**properties**](#agrag-common-data_models-discovery-DiscoveredRelation-properties) (<code>dict\[str, object\]</code>) – The other stored fields of the relation.
- [**support**](#agrag-common-data_models-discovery-DiscoveredRelation-support) (<code>list\[[RelationSupport](RelationSupport.md)\]</code>) – The passages that state it, with their quotes.

## `meaning` \{#agrag-common-data_models-discovery-DiscoveredRelation-meaning}

```python
meaning: str
```

## `mirror_id` \{#agrag-common-data_models-discovery-DiscoveredRelation-mirror_id}

```python
mirror_id: str | None = None
```

## `properties` \{#agrag-common-data_models-discovery-DiscoveredRelation-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```

## `relation_id` \{#agrag-common-data_models-discovery-DiscoveredRelation-relation_id}

```python
relation_id: str
```

## `relation_type` \{#agrag-common-data_models-discovery-DiscoveredRelation-relation_type}

```python
relation_type: str
```

## `source` \{#agrag-common-data_models-discovery-DiscoveredRelation-source}

```python
source: RelationEndpoint
```

## `support` \{#agrag-common-data_models-discovery-DiscoveredRelation-support}

```python
support: list[RelationSupport]
```

## `symmetric` \{#agrag-common-data_models-discovery-DiscoveredRelation-symmetric}

```python
symmetric: bool
```

## `target` \{#agrag-common-data_models-discovery-DiscoveredRelation-target}

```python
target: RelationEndpoint
```
