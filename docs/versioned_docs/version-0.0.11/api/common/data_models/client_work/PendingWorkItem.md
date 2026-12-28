---
title: agrag.common.data_models.client_work.PendingWorkItem
sidebar_label: PendingWorkItem
---

# `agrag.common.data_models.client_work.PendingWorkItem` \{#agrag-common-data_models-client_work-PendingWorkItem}

Bases: <code>BaseModel</code>

One pending item and the input a client needs to complete it.

**Attributes:**

- [**item_id**](#agrag-common-data_models-client_work-PendingWorkItem-item_id) (<code>str</code>) – Opaque work item key the client echoes in its result. It is
  not a chunk or candidate id.
- [**content_version**](#agrag-common-data_models-client_work-PendingWorkItem-content_version) (<code>str</code>) – Hash of the inputs the item was built from. A result
  is stale when the graph no longer reports this version.
- [**input**](#agrag-common-data_models-client_work-PendingWorkItem-input) (<code>dict\[str, object\]</code>) – The untrusted source text and context for the item.

## `content_version` \{#agrag-common-data_models-client_work-PendingWorkItem-content_version}

```python
content_version: str
```

## `input` \{#agrag-common-data_models-client_work-PendingWorkItem-input}

```python
input: dict[str, object]
```

## `item_id` \{#agrag-common-data_models-client_work-PendingWorkItem-item_id}

```python
item_id: str
```
