---
title: agrag.common.data_models.discovery.RelationEndpoint
sidebar_label: RelationEndpoint
---

# `agrag.common.data_models.discovery.RelationEndpoint` \{#agrag-common-data_models-discovery-RelationEndpoint}

Bases: <code>BaseModel</code>

One end of a stored relation.

**Attributes:**

- [**stored_id**](#agrag-common-data_models-discovery-RelationEndpoint-stored_id) (<code>str</code>) – The entity the relation is stored on.
- [**entity_id**](#agrag-common-data_models-discovery-RelationEndpoint-entity_id) (<code>str</code>) – The id that shows the matched group of that entity.
- [**name**](#agrag-common-data_models-discovery-RelationEndpoint-name) (<code>str</code>) – The name the group is shown by.
- [**other_names**](#agrag-common-data_models-discovery-RelationEndpoint-other_names) (<code>list\[str\]</code>) – Every other member name.
- [**label**](#agrag-common-data_models-discovery-RelationEndpoint-label) (<code>str</code>) – The effective schema type.

## `entity_id` \{#agrag-common-data_models-discovery-RelationEndpoint-entity_id}

```python
entity_id: str
```

## `label` \{#agrag-common-data_models-discovery-RelationEndpoint-label}

```python
label: str
```

## `name` \{#agrag-common-data_models-discovery-RelationEndpoint-name}

```python
name: str
```

## `other_names` \{#agrag-common-data_models-discovery-RelationEndpoint-other_names}

```python
other_names: list[str] = Field(default_factory=list)
```

## `stored_id` \{#agrag-common-data_models-discovery-RelationEndpoint-stored_id}

```python
stored_id: str
```
