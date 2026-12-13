---
title: agrag.common.data_models.entity_search.ExplorationNode
sidebar_label: ExplorationNode
---

# `agrag.common.data_models.entity_search.ExplorationNode` \{#agrag-common-data_models-entity_search-ExplorationNode}

Bases: <code>BaseModel</code>

An entity shown in an exploration, including its starting entity.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-entity_search-ExplorationNode-entity_id) (<code>str</code>) – The id of the member that shows the group, which is the member
  with the most passages in scope.
- [**label**](#agrag-common-data_models-entity_search-ExplorationNode-label) (<code>str</code>) – The entity's effective schema type.
- [**name**](#agrag-common-data_models-entity_search-ExplorationNode-name) (<code>str</code>) – The name the group is shown by.
- [**other_names**](#agrag-common-data_models-entity_search-ExplorationNode-other_names) (<code>list\[str\]</code>) – The other names of the matched entities in the group.
- [**depth**](#agrag-common-data_models-entity_search-ExplorationNode-depth) (<code>int</code>) – The number of relations from the start entity. The root has depth
  zero, and reached entities have depth one or greater.
- [**properties**](#agrag-common-data_models-entity_search-ExplorationNode-properties) (<code>dict\[str, object\]</code>) – The shown entity's declared properties, without internal fields.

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

## `other_names` \{#agrag-common-data_models-entity_search-ExplorationNode-other_names}

```python
other_names: list[str] = Field(default_factory=list)
```

## `properties` \{#agrag-common-data_models-entity_search-ExplorationNode-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```
