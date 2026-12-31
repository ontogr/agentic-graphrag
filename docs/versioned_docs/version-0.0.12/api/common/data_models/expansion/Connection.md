---
title: agrag.common.data_models.expansion.Connection
sidebar_label: Connection
---

# `agrag.common.data_models.expansion.Connection` \{#agrag-common-data_models-expansion-Connection}

Bases: <code>BaseModel</code>

One link between the expanded record and another.

**Attributes:**

- [**kind**](#agrag-common-data_models-expansion-Connection-kind) (<code>[ConnectionKind](ConnectionKind.md)</code>) – What joins them.
- [**basis**](#agrag-common-data_models-expansion-Connection-basis) (<code>Literal['assertion', 'claim', 'navigation']</code>) – `assertion` for a relation that a passage states and for its ends.
  `claim` for an entity that a claim names, where the polarity, modality
  and holder of the claim decide what is said. `navigation` for a link
  that helps to find records and says nothing about the world.
- [**orientation**](#agrag-common-data_models-expansion-Connection-orientation) (<code>Literal['outgoing', 'incoming', 'symmetric']</code>) – `outgoing` when the link runs from the origin to the target,
  `incoming` when it runs the other way, or `symmetric`. Links run from
  the source to the target of a relation, from a passage to what it names,
  states or claims, from a claim to its entities, from a document to its
  passages, from an entity to its members, and in reading order.
- [**origin**](#agrag-common-data_models-expansion-Connection-origin) (<code>[RecordKey](RecordKey.md)</code>) – The expanded record, with the stored entity that carries the link.
- [**target**](#agrag-common-data_models-expansion-Connection-target) (<code>[RecordRef](RecordRef.md)</code>) – The other record.
- [**role**](#agrag-common-data_models-expansion-Connection-role) (<code>Literal['source', 'target'] | None</code>) – For an end of a relation, which end it is as stored.
- [**backing**](#agrag-common-data_models-expansion-Connection-backing) (<code>[RecordKey](RecordKey.md) | None</code>) – The relation or claim that holds the link, or None when the link is
  not part of one.
- [**stored_edge**](#agrag-common-data_models-expansion-Connection-stored_edge) (<code>str | None</code>) – The type of the graph edge between the two stored records, or
  None when the link is read from a property or through another node.
- [**sources**](#agrag-common-data_models-expansion-Connection-sources) (<code>list\[[SourceRef](SourceRef.md)\]</code>) – Every visible place that states the link. Empty when the link is
  not a statement of a passage.

## `backing` \{#agrag-common-data_models-expansion-Connection-backing}

```python
backing: RecordKey | None = None
```

## `basis` \{#agrag-common-data_models-expansion-Connection-basis}

```python
basis: Literal['assertion', 'claim', 'navigation']
```

## `kind` \{#agrag-common-data_models-expansion-Connection-kind}

```python
kind: ConnectionKind
```

## `orientation` \{#agrag-common-data_models-expansion-Connection-orientation}

```python
orientation: Literal['outgoing', 'incoming', 'symmetric']
```

## `origin` \{#agrag-common-data_models-expansion-Connection-origin}

```python
origin: RecordKey
```

## `role` \{#agrag-common-data_models-expansion-Connection-role}

```python
role: Literal['source', 'target'] | None = None
```

## `sources` \{#agrag-common-data_models-expansion-Connection-sources}

```python
sources: list[SourceRef] = Field(default_factory=list)
```

## `stored_edge` \{#agrag-common-data_models-expansion-Connection-stored_edge}

```python
stored_edge: str | None = None
```

## `target` \{#agrag-common-data_models-expansion-Connection-target}

```python
target: RecordRef
```
