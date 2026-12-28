---
title: agrag.common.data_models.record_view.RecordAddress
sidebar_label: RecordAddress
---

# `agrag.common.data_models.record_view.RecordAddress` \{#agrag-common-data_models-record_view-RecordAddress}

```python
RecordAddress(kind:HandleKind, id:str, passage_id:str | None = None) -> None
```

The stored record behind a handle.

**Attributes:**

- [**kind**](#agrag-common-data_models-record_view-RecordAddress-kind) (<code>[HandleKind](HandleKind.md)</code>) – The kind of the record.
- [**id**](#agrag-common-data_models-record_view-RecordAddress-id) (<code>str</code>) – Its stored id: a graph id, an evidence id, or the key of a document.
- [**passage_id**](#agrag-common-data_models-record_view-RecordAddress-passage_id) (<code>str | None</code>) – For a span, the evidence id of the passage that holds it.

## `id` \{#agrag-common-data_models-record_view-RecordAddress-id}

```python
id: str
```

## `kind` \{#agrag-common-data_models-record_view-RecordAddress-kind}

```python
kind: HandleKind
```

## `passage_id` \{#agrag-common-data_models-record_view-RecordAddress-passage_id}

```python
passage_id: str | None = None
```
