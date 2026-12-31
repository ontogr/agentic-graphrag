---
title: agrag.common.data_models.inspection.SameNameEntity
sidebar_label: SameNameEntity
---

# `agrag.common.data_models.inspection.SameNameEntity` \{#agrag-common-data_models-inspection-SameNameEntity}

Bases: <code>BaseModel</code>

Another entity that carries one of the names. Resolution did not join them.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-inspection-SameNameEntity-entity_id) (<code>str</code>) – The id that shows the other group.
- [**label**](#agrag-common-data_models-inspection-SameNameEntity-label) (<code>str</code>) – Its effective schema type.
- [**name**](#agrag-common-data_models-inspection-SameNameEntity-name) (<code>str</code>) – The name it is shown by.
- [**description**](#agrag-common-data_models-inspection-SameNameEntity-description) (<code>str</code>) – Its distinct member descriptions.
- [**shared_names**](#agrag-common-data_models-inspection-SameNameEntity-shared_names) (<code>list\[str\]</code>) – Its names and aliases that match.
- [**support**](#agrag-common-data_models-inspection-SameNameEntity-support) (<code>list\[[SupportingPassage](../entity_search/SupportingPassage.md)\]</code>) – Every current passage in scope that mentions it.

## `description` \{#agrag-common-data_models-inspection-SameNameEntity-description}

```python
description: str = ''
```

## `entity_id` \{#agrag-common-data_models-inspection-SameNameEntity-entity_id}

```python
entity_id: str
```

## `label` \{#agrag-common-data_models-inspection-SameNameEntity-label}

```python
label: str
```

## `name` \{#agrag-common-data_models-inspection-SameNameEntity-name}

```python
name: str
```

## `shared_names` \{#agrag-common-data_models-inspection-SameNameEntity-shared_names}

```python
shared_names: list[str]
```

## `support` \{#agrag-common-data_models-inspection-SameNameEntity-support}

```python
support: list[SupportingPassage] = Field(default_factory=list)
```
