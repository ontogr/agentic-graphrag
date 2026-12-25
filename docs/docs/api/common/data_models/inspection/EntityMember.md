---
title: agrag.common.data_models.inspection.EntityMember
sidebar_label: EntityMember
---

# `agrag.common.data_models.inspection.EntityMember` \{#agrag-common-data_models-inspection-EntityMember}

Bases: <code>BaseModel</code>

One stored entity of a matched group, as extraction wrote it.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-inspection-EntityMember-entity_id) (<code>str</code>) – The id of the stored entity.
- [**name**](#agrag-common-data_models-inspection-EntityMember-name) (<code>str</code>) – Its name.
- [**aliases**](#agrag-common-data_models-inspection-EntityMember-aliases) (<code>list\[str\]</code>) – Other names that its passages give it.
- [**description**](#agrag-common-data_models-inspection-EntityMember-description) (<code>str</code>) – Its description.

## `aliases` \{#agrag-common-data_models-inspection-EntityMember-aliases}

```python
aliases: list[str] = Field(default_factory=list)
```

## `description` \{#agrag-common-data_models-inspection-EntityMember-description}

```python
description: str = ''
```

## `entity_id` \{#agrag-common-data_models-inspection-EntityMember-entity_id}

```python
entity_id: str
```

## `name` \{#agrag-common-data_models-inspection-EntityMember-name}

```python
name: str
```
