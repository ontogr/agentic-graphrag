---
title: agrag.common.data_models.record_view.ReplyItem
sidebar_label: ReplyItem
---

# `agrag.common.data_models.record_view.ReplyItem` \{#agrag-common-data_models-record_view-ReplyItem}

Bases: <code>BaseModel</code>

One item that a reply delivers, whole or in part.

**Attributes:**

- [**handle**](#agrag-common-data_models-record_view-ReplyItem-handle) (<code>str</code>) – The handle as the caller gave it, or the handle of a listed record.
- [**status**](#agrag-common-data_models-record_view-ReplyItem-status) (<code>[ItemStatus](ItemStatus.md)</code>) – What happened to it.
- [**whole**](#agrag-common-data_models-record_view-ReplyItem-whole) (<code>bool</code>) – Whether this reply holds the text of the item from start to end.
- [**documents**](#agrag-common-data_models-record_view-ReplyItem-documents) (<code>list\[str\]</code>) – Keys of the documents that the item shows without a document
  handle, such as the support of an entity.
- [**read_evidence_id**](#agrag-common-data_models-record_view-ReplyItem-read_evidence_id) (<code>str | None</code>) – The evidence id of the original text that this reply
  delivers, in part or whole. None for an item without original text.
- [**evidence_id**](#agrag-common-data_models-record_view-ReplyItem-evidence_id) (<code>str | None</code>) – The evidence id that the item prints for its original text,
  set once the reply holds all of that text. None otherwise.

## `documents` \{#agrag-common-data_models-record_view-ReplyItem-documents}

```python
documents: list[str] = Field(default_factory=list)
```

## `evidence_id` \{#agrag-common-data_models-record_view-ReplyItem-evidence_id}

```python
evidence_id: str | None = None
```

## `handle` \{#agrag-common-data_models-record_view-ReplyItem-handle}

```python
handle: str
```

## `read_evidence_id` \{#agrag-common-data_models-record_view-ReplyItem-read_evidence_id}

```python
read_evidence_id: str | None = None
```

## `status` \{#agrag-common-data_models-record_view-ReplyItem-status}

```python
status: ItemStatus
```

## `whole` \{#agrag-common-data_models-record_view-ReplyItem-whole}

```python
whole: bool = True
```
