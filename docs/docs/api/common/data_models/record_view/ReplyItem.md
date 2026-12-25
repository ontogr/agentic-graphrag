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

## `handle` \{#agrag-common-data_models-record_view-ReplyItem-handle}

```python
handle: str
```

## `status` \{#agrag-common-data_models-record_view-ReplyItem-status}

```python
status: ItemStatus
```

## `whole` \{#agrag-common-data_models-record_view-ReplyItem-whole}

```python
whole: bool = True
```
