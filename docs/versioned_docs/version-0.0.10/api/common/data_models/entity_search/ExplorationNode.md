---
title: agrag.common.data_models.entity_search.ExplorationNode
sidebar_label: ExplorationNode
---

# `agrag.common.data_models.entity_search.ExplorationNode` \{#agrag-common-data_models-entity_search-ExplorationNode}

Bases: <code>BaseModel</code>

An entity reached by exploration.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-entity_search-ExplorationNode-entity_id) (<code>str</code>) – The id of the entity node.
- [**label**](#agrag-common-data_models-entity_search-ExplorationNode-label) (<code>str</code>) – The entity's effective schema type.
- [**name**](#agrag-common-data_models-entity_search-ExplorationNode-name) (<code>str</code>) – The entity name.
- [**depth**](#agrag-common-data_models-entity_search-ExplorationNode-depth) (<code>int</code>) – The number of relations from the start entity, at least one.
- [**properties**](#agrag-common-data_models-entity_search-ExplorationNode-properties) (<code>dict\[str, object\]</code>) – The entity's declared properties, without internal fields.

## `depth` \{#agrag-common-data_models-entity_search-ExplorationNode-depth}

```python
depth: int
```

## `entity_id` \{#agrag-common-data_models-entity_search-ExplorationNode-entity_id}

```python
entity_id: str
```

## `label` \{#agrag-common-data_models-entity_search-ExplorationNode-label}

```python
label: str
```

## `name` \{#agrag-common-data_models-entity_search-ExplorationNode-name}

```python
name: str
```

## `properties` \{#agrag-common-data_models-entity_search-ExplorationNode-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```
