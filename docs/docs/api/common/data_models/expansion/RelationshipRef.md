---
title: agrag.common.data_models.expansion.RelationshipRef
sidebar_label: RelationshipRef
---

# `agrag.common.data_models.expansion.RelationshipRef` \{#agrag-common-data_models-expansion-RelationshipRef}

Bases: <code>\_Address</code>

A stated relation. Relations that repeat a fact keep their own ids.

**Attributes:**

- [**relation_type**](#agrag-common-data_models-expansion-RelationshipRef-relation_type) (<code>str</code>) – The schema type.
- [**meaning**](#agrag-common-data_models-expansion-RelationshipRef-meaning) (<code>str</code>) – The type's description in the schema.
- [**symmetric**](#agrag-common-data_models-expansion-RelationshipRef-symmetric) (<code>bool</code>) – Whether the relation holds in both directions.
- [**mirror_id**](#agrag-common-data_models-expansion-RelationshipRef-mirror_id) (<code>str | None</code>) – The id of the same relation stored in the other direction, or None.
- [**source**](#agrag-common-data_models-expansion-RelationshipRef-source) (<code>[EntityRef](EntityRef.md)</code>) – The stored start.
- [**target**](#agrag-common-data_models-expansion-RelationshipRef-target) (<code>[EntityRef](EntityRef.md)</code>) – The stored end.
- [**properties**](#agrag-common-data_models-expansion-RelationshipRef-properties) (<code>dict\[str, object\]</code>) – The other stored fields.

## `id` \{#agrag-common-data_models-expansion-RelationshipRef-id}

```python
id: str
```

## `kind` \{#agrag-common-data_models-expansion-RelationshipRef-kind}

```python
kind: Literal[RecordKind.RELATIONSHIP] = RecordKind.RELATIONSHIP
```

## `meaning` \{#agrag-common-data_models-expansion-RelationshipRef-meaning}

```python
meaning: str
```

## `mirror_id` \{#agrag-common-data_models-expansion-RelationshipRef-mirror_id}

```python
mirror_id: str | None = None
```

## `properties` \{#agrag-common-data_models-expansion-RelationshipRef-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```

## `relation_type` \{#agrag-common-data_models-expansion-RelationshipRef-relation_type}

```python
relation_type: str
```

## `source` \{#agrag-common-data_models-expansion-RelationshipRef-source}

```python
source: EntityRef
```

## `stored_id` \{#agrag-common-data_models-expansion-RelationshipRef-stored_id}

```python
stored_id: str | None = None
```

## `symmetric` \{#agrag-common-data_models-expansion-RelationshipRef-symmetric}

```python
symmetric: bool
```

## `target` \{#agrag-common-data_models-expansion-RelationshipRef-target}

```python
target: EntityRef
```
