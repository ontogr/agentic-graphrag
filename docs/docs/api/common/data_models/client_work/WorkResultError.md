---
title: agrag.common.data_models.client_work.WorkResultError
sidebar_label: WorkResultError
---

# `agrag.common.data_models.client_work.WorkResultError` \{#agrag-common-data_models-client_work-WorkResultError}

Bases: <code>BaseModel</code>

A correctable validation error for one submitted result.

**Attributes:**

- [**item_id**](#agrag-common-data_models-client_work-WorkResultError-item_id) (<code>str</code>) – The item whose result was refused.
- [**path**](#agrag-common-data_models-client_work-WorkResultError-path) (<code>str</code>) – JSON path of the offending field, or the item root.
- [**message**](#agrag-common-data_models-client_work-WorkResultError-message) (<code>str</code>) – What the client must change.

## `item_id` \{#agrag-common-data_models-client_work-WorkResultError-item_id}

```python
item_id: str
```

## `message` \{#agrag-common-data_models-client_work-WorkResultError-message}

```python
message: str
```

## `path` \{#agrag-common-data_models-client_work-WorkResultError-path}

```python
path: str
```
