---
title: agrag.common.data_models.expansion.EntityRef
sidebar_label: EntityRef
---

# `agrag.common.data_models.expansion.EntityRef` \{#agrag-common-data_models-expansion-EntityRef}

Bases: <code>\_Address</code>

An entity.

**Attributes:**

- [**name**](#agrag-common-data_models-expansion-EntityRef-name) (<code>str</code>) – The name its matched group is shown by. For a member, its own name.
- [**other_names**](#agrag-common-data_models-expansion-EntityRef-other_names) (<code>list\[str\]</code>) – Every other visible name of the group. Empty for a member.
- [**label**](#agrag-common-data_models-expansion-EntityRef-label) (<code>str</code>) – The effective schema type of the group.
- [**aliases**](#agrag-common-data_models-expansion-EntityRef-aliases) (<code>list\[str\]</code>) – Other names that passages give a member. Only set for a member.
- [**description**](#agrag-common-data_models-expansion-EntityRef-description) (<code>str | None</code>) – The description of a member or of the expanded entity.
- [**properties**](#agrag-common-data_models-expansion-EntityRef-properties) (<code>dict\[str, object\] | None</code>) – The other stored schema properties. Only set for the expanded
  entity.
- [**current**](#agrag-common-data_models-expansion-EntityRef-current) (<code>bool | None</code>) – Whether a current passage mentions it. Only set for a member and for
  the expanded entity. When it is False, the name and description come from
  a superseded version.

## `aliases` \{#agrag-common-data_models-expansion-EntityRef-aliases}

```python
aliases: list[str] = Field(default_factory=list)
```

## `current` \{#agrag-common-data_models-expansion-EntityRef-current}

```python
current: bool | None = None
```

## `description` \{#agrag-common-data_models-expansion-EntityRef-description}

```python
description: str | None = None
```

## `id` \{#agrag-common-data_models-expansion-EntityRef-id}

```python
id: str
```

## `kind` \{#agrag-common-data_models-expansion-EntityRef-kind}

```python
kind: Literal[RecordKind.ENTITY] = RecordKind.ENTITY
```

## `label` \{#agrag-common-data_models-expansion-EntityRef-label}

```python
label: str
```

## `name` \{#agrag-common-data_models-expansion-EntityRef-name}

```python
name: str
```

## `other_names` \{#agrag-common-data_models-expansion-EntityRef-other_names}

```python
other_names: list[str] = Field(default_factory=list)
```

## `properties` \{#agrag-common-data_models-expansion-EntityRef-properties}

```python
properties: dict[str, object] | None = None
```

## `stored_id` \{#agrag-common-data_models-expansion-EntityRef-stored_id}

```python
stored_id: str | None = None
```
