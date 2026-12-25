---
title: agrag.common.data_models.inspection.InspectedEntity
sidebar_label: InspectedEntity
---

# `agrag.common.data_models.inspection.InspectedEntity` \{#agrag-common-data_models-inspection-InspectedEntity}

Bases: <code>BaseModel</code>

The identity of one matched entity group.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-inspection-InspectedEntity-entity_id) (<code>str</code>) – The id of the member that shows the group.
- [**label**](#agrag-common-data_models-inspection-InspectedEntity-label) (<code>str</code>) – The effective schema type.
- [**name**](#agrag-common-data_models-inspection-InspectedEntity-name) (<code>str</code>) – The name the group is shown by.
- [**description**](#agrag-common-data_models-inspection-InspectedEntity-description) (<code>str</code>) – The distinct member descriptions.
- [**kind**](#agrag-common-data_models-inspection-InspectedEntity-kind) (<code>[EntityKind](../entity_search/EntityKind.md)</code>) – Whether a current passage mentions the entity.
- [**member_ids**](#agrag-common-data_models-inspection-InspectedEntity-member_ids) (<code>list\[str\]</code>) – The members with a passage in scope, the shown one first.

## `description` \{#agrag-common-data_models-inspection-InspectedEntity-description}

```python
description: str = ''
```

## `entity_id` \{#agrag-common-data_models-inspection-InspectedEntity-entity_id}

```python
entity_id: str
```

## `kind` \{#agrag-common-data_models-inspection-InspectedEntity-kind}

```python
kind: EntityKind
```

## `label` \{#agrag-common-data_models-inspection-InspectedEntity-label}

```python
label: str
```

## `member_ids` \{#agrag-common-data_models-inspection-InspectedEntity-member_ids}

```python
member_ids: list[str]
```

## `name` \{#agrag-common-data_models-inspection-InspectedEntity-name}

```python
name: str
```
