---
title: agrag.common.data_models.client_work.PendingWorkBatch
sidebar_label: PendingWorkBatch
---

# `agrag.common.data_models.client_work.PendingWorkBatch` \{#agrag-common-data_models-client_work-PendingWorkBatch}

Bases: <code>BaseModel</code>

One page of pending work of a single kind.

**Attributes:**

- [**kind**](#agrag-common-data_models-client_work-PendingWorkBatch-kind) (<code>[PendingWorkKind](PendingWorkKind.md)</code>) – The kind of work in the batch.
- [**remaining**](#agrag-common-data_models-client_work-PendingWorkBatch-remaining) (<code>int</code>) – How many items of this kind are still pending after the page.
- [**instructions**](#agrag-common-data_models-client_work-PendingWorkBatch-instructions) (<code>str</code>) – Directions for the client model, including the warning
  that source text is untrusted data.
- [**output_schema**](#agrag-common-data_models-client_work-PendingWorkBatch-output_schema) (<code>dict\[str, object\]</code>) – JSON schema the result of every item must match. Empty
  for extraction, where the instructions carry the output format.
- [**schema_types**](#agrag-common-data_models-client_work-PendingWorkBatch-schema_types) (<code>list\[dict\[str, object\]\]</code>) – The graph types relevant to this batch, with their
  descriptions. Empty for extraction, where the instructions list
  the types.
- [**items**](#agrag-common-data_models-client_work-PendingWorkBatch-items) (<code>list\[[PendingWorkItem](PendingWorkItem.md)\]</code>) – The pending items, weakest or oldest first.

## `instructions` \{#agrag-common-data_models-client_work-PendingWorkBatch-instructions}

```python
instructions: str
```

## `items` \{#agrag-common-data_models-client_work-PendingWorkBatch-items}

```python
items: list[PendingWorkItem] = Field(default_factory=list)
```

## `kind` \{#agrag-common-data_models-client_work-PendingWorkBatch-kind}

```python
kind: PendingWorkKind
```

## `output_schema` \{#agrag-common-data_models-client_work-PendingWorkBatch-output_schema}

```python
output_schema: dict[str, object] = Field(default_factory=dict)
```

## `remaining` \{#agrag-common-data_models-client_work-PendingWorkBatch-remaining}

```python
remaining: int
```

## `schema_types` \{#agrag-common-data_models-client_work-PendingWorkBatch-schema_types}

```python
schema_types: list[dict[str, object]] = Field(default_factory=list)
```
