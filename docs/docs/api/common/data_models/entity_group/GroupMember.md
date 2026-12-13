---
title: agrag.common.data_models.entity_group.GroupMember
sidebar_label: GroupMember
---

# `agrag.common.data_models.entity_group.GroupMember` \{#agrag-common-data_models-entity_group-GroupMember}

Bases: <code>BaseModel</code>

One entity of a group.

**Attributes:**

- [**id**](#agrag-common-data_models-entity_group-GroupMember-id) (<code>UUID</code>) – The entity id.
- [**name**](#agrag-common-data_models-entity_group-GroupMember-name) (<code>str</code>) – The entity name.
- [**passage_count**](#agrag-common-data_models-entity_group-GroupMember-passage_count) (<code>int</code>) – The passages that mention the entity, which ranks its name.

## `id` \{#agrag-common-data_models-entity_group-GroupMember-id}

```python
id: UUID
```

## `name` \{#agrag-common-data_models-entity_group-GroupMember-name}

```python
name: str
```

## `passage_count` \{#agrag-common-data_models-entity_group-GroupMember-passage_count}

```python
passage_count: int = 0
```
