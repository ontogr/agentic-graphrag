---
title: agrag.common.data_models.client_work.WorkResult
sidebar_label: WorkResult
---

# `agrag.common.data_models.client_work.WorkResult` \{#agrag-common-data_models-client_work-WorkResult}

Bases: <code>BaseModel</code>

A client's result for one pending item.

**Attributes:**

- [**item_id**](#agrag-common-data_models-client_work-WorkResult-item_id) (<code>str</code>) – The id from the pending batch.
- [**content_version**](#agrag-common-data_models-client_work-WorkResult-content_version) (<code>str</code>) – The version from the pending batch.
- [**output**](#agrag-common-data_models-client_work-WorkResult-output) (<code>dict\[str, object\]</code>) – The result body, validated before any write starts.

## `content_version` \{#agrag-common-data_models-client_work-WorkResult-content_version}

```python
content_version: str
```

## `item_id` \{#agrag-common-data_models-client_work-WorkResult-item_id}

```python
item_id: str
```

## `output` \{#agrag-common-data_models-client_work-WorkResult-output}

```python
output: dict[str, object]
```
