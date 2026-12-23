---
title: agrag.common.data_models.entity_group.EntityGroup
sidebar_label: EntityGroup
---

# `agrag.common.data_models.entity_group.EntityGroup` \{#agrag-common-data_models-entity_group-EntityGroup}

Bases: <code>BaseModel</code>

Entities that matches join into one thing. A lone entity is a group of one.

Each member is one name in one passage, so the same name can appear on several
members. The order ranks a name by the passages of all members with that name.

**Attributes:**

- [**members**](#agrag-common-data_models-entity_group-EntityGroup-members) (<code>list\[[GroupMember](GroupMember.md)\]</code>) – The entities, the shown one first: most passages of its name, then
  the longer name, then the most passages of the member, then the lower id.

## `member_ids` \{#agrag-common-data_models-entity_group-EntityGroup-member_ids}

```python
member_ids: list[UUID]
```

The ids of all members, the shown one first.

## `members` \{#agrag-common-data_models-entity_group-EntityGroup-members}

```python
members: list[GroupMember] = Field(min_length=1)
```

## `other_names` \{#agrag-common-data_models-entity_group-EntityGroup-other_names}

```python
other_names: list[str]
```

The distinct member names other than the shown one.

## `shown_id` \{#agrag-common-data_models-entity_group-EntityGroup-shown_id}

```python
shown_id: UUID
```

The member id that stands for the group.

## `shown_name` \{#agrag-common-data_models-entity_group-EntityGroup-shown_name}

```python
shown_name: str
```

The name the group is shown by.
