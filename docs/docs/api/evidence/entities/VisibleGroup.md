---
title: agrag.evidence.entities.VisibleGroup
sidebar_label: VisibleGroup
---

# `agrag.evidence.entities.VisibleGroup` \{#agrag-evidence-entities-VisibleGroup}

```python
VisibleGroup(entity_id:str, name:str, other_names:list[str], label:str, properties:dict[str, object], member_ids:list[str], supports:list[SupportingPassage] = list()) -> None
```

A matched group, with the members that have a passage in scope.

**Attributes:**

- [**entity_id**](#agrag-evidence-entities-VisibleGroup-entity_id) (<code>str</code>) – The id of the member that shows the group.
- [**name**](#agrag-evidence-entities-VisibleGroup-name) (<code>str</code>) – The name the group is shown by.
- [**other_names**](#agrag-evidence-entities-VisibleGroup-other_names) (<code>list\[str\]</code>) – The other names of the group, up to the reply cap.
- [**label**](#agrag-evidence-entities-VisibleGroup-label) (<code>str</code>) – The effective type of the shown member.
- [**properties**](#agrag-evidence-entities-VisibleGroup-properties) (<code>dict\[str, object\]</code>) – The schema properties of the group, merged over its members
  with a visible passage in scope.
- [**member_ids**](#agrag-evidence-entities-VisibleGroup-member_ids) (<code>list\[str\]</code>) – The members with a passage in scope, the shown one first.
- [**supports**](#agrag-evidence-entities-VisibleGroup-supports) (<code>list\[[SupportingPassage](../../common/data_models/entity_search/SupportingPassage.md)\]</code>) – Visible passages of the members, up to the support limit.

## `entity_id` \{#agrag-evidence-entities-VisibleGroup-entity_id}

```python
entity_id: str
```

## `kind` \{#agrag-evidence-entities-VisibleGroup-kind}

```python
kind: EntityKind
```

Return SUPPORTED when a visible passage mentions the group.

## `label` \{#agrag-evidence-entities-VisibleGroup-label}

```python
label: str
```

## `member_ids` \{#agrag-evidence-entities-VisibleGroup-member_ids}

```python
member_ids: list[str]
```

## `name` \{#agrag-evidence-entities-VisibleGroup-name}

```python
name: str
```

## `other_names` \{#agrag-evidence-entities-VisibleGroup-other_names}

```python
other_names: list[str]
```

## `properties` \{#agrag-evidence-entities-VisibleGroup-properties}

```python
properties: dict[str, object]
```

## `supports` \{#agrag-evidence-entities-VisibleGroup-supports}

```python
supports: list[SupportingPassage] = field(default_factory=list)
```
