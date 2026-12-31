---
title: agrag.common.data_models.discovery.DiscoveredEntity
sidebar_label: DiscoveredEntity
---

# `agrag.common.data_models.discovery.DiscoveredEntity` \{#agrag-common-data_models-discovery-DiscoveredEntity}

Bases: <code>BaseModel</code>

One matched entity group.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-discovery-DiscoveredEntity-entity_id) (<code>str</code>) – The id of the member that shows the group.
- [**label**](#agrag-common-data_models-discovery-DiscoveredEntity-label) (<code>str</code>) – The effective schema type.
- [**name**](#agrag-common-data_models-discovery-DiscoveredEntity-name) (<code>str</code>) – The name the group is shown by.
- [**other_names**](#agrag-common-data_models-discovery-DiscoveredEntity-other_names) (<code>list\[str\]</code>) – Every other member name.
- [**aliases**](#agrag-common-data_models-discovery-DiscoveredEntity-aliases) (<code>list\[str\]</code>) – Other names that passages give a member. An alias does not join
  two entities.
- [**member_ids**](#agrag-common-data_models-discovery-DiscoveredEntity-member_ids) (<code>list\[str\]</code>) – The members with a passage in scope, the shown one first.
- [**shared_name_ids**](#agrag-common-data_models-discovery-DiscoveredEntity-shared_name_ids) (<code>list\[str\]</code>) – Other groups that carry one of the same names or aliases.
  They are separate things as far as the graph knows. Their order
  follows what they show, so it is the same when the graph is built
  again.
- [**description**](#agrag-common-data_models-discovery-DiscoveredEntity-description) (<code>str</code>) – The distinct member descriptions.
- [**properties**](#agrag-common-data_models-discovery-DiscoveredEntity-properties) (<code>dict\[str, object\]</code>) – The other stored schema properties of the group.
- [**kind**](#agrag-common-data_models-discovery-DiscoveredEntity-kind) (<code>[EntityKind](../entity_search/EntityKind.md)</code>) – Whether a current passage mentions the entity.
- [**support**](#agrag-common-data_models-discovery-DiscoveredEntity-support) (<code>list\[[SupportingPassage](../entity_search/SupportingPassage.md)\]</code>) – Every current passage in scope that mentions the entity.

## `aliases` \{#agrag-common-data_models-discovery-DiscoveredEntity-aliases}

```python
aliases: list[str] = Field(default_factory=list)
```

## `description` \{#agrag-common-data_models-discovery-DiscoveredEntity-description}

```python
description: str = ''
```

## `entity_id` \{#agrag-common-data_models-discovery-DiscoveredEntity-entity_id}

```python
entity_id: str
```

## `kind` \{#agrag-common-data_models-discovery-DiscoveredEntity-kind}

```python
kind: EntityKind
```

## `label` \{#agrag-common-data_models-discovery-DiscoveredEntity-label}

```python
label: str
```

## `member_ids` \{#agrag-common-data_models-discovery-DiscoveredEntity-member_ids}

```python
member_ids: list[str]
```

## `name` \{#agrag-common-data_models-discovery-DiscoveredEntity-name}

```python
name: str
```

## `other_names` \{#agrag-common-data_models-discovery-DiscoveredEntity-other_names}

```python
other_names: list[str] = Field(default_factory=list)
```

## `properties` \{#agrag-common-data_models-discovery-DiscoveredEntity-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```

## `shared_name_ids` \{#agrag-common-data_models-discovery-DiscoveredEntity-shared_name_ids}

```python
shared_name_ids: list[str] = Field(default_factory=list)
```

## `support` \{#agrag-common-data_models-discovery-DiscoveredEntity-support}

```python
support: list[SupportingPassage] = Field(default_factory=list)
```
