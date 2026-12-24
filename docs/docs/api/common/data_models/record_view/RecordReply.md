---
title: agrag.common.data_models.record_view.RecordReply
sidebar_label: RecordReply
---

# `agrag.common.data_models.record_view.RecordReply` \{#agrag-common-data_models-record_view-RecordReply}

Bases: <code>BaseModel</code>

Records as text for a model, or a part of them that can be continued.

`next_cursor` is about the delivery: more of the same answer is waiting.
`coverage` is about the answer: whether everything it needed could be read.

**Attributes:**

- [**view_id**](#agrag-common-data_models-record_view-RecordReply-view_id) (<code>str</code>) – The view that the handles in the text belong to.
- [**text**](#agrag-common-data_models-record_view-RecordReply-text) (<code>str</code>) – The rendered records. When an item is split, its piece follows the
  first line, and the pieces of all replies join without a gap.
- [**items**](#agrag-common-data_models-record_view-RecordReply-items) (<code>list\[[ReplyItem](ReplyItem.md)\]</code>) – The items with text in this reply, in order.
- [**total**](#agrag-common-data_models-record_view-RecordReply-total) (<code>int</code>) – The number of items in the whole answer, as far as it could be read.
- [**next_cursor**](#agrag-common-data_models-record_view-RecordReply-next_cursor) (<code>str | None</code>) – Continues the answer, or None at its end.
- [**coverage**](#agrag-common-data_models-record_view-RecordReply-coverage) (<code>[EvidenceCoverage](../evidence/EvidenceCoverage.md)</code>) – `exhausted` when every read for this reply finished, else
  `interrupted`. The text names what is missing.

## `coverage` \{#agrag-common-data_models-record_view-RecordReply-coverage}

```python
coverage: EvidenceCoverage
```

## `items` \{#agrag-common-data_models-record_view-RecordReply-items}

```python
items: list[ReplyItem] = Field(default_factory=list)
```

## `next_cursor` \{#agrag-common-data_models-record_view-RecordReply-next_cursor}

```python
next_cursor: str | None = None
```

## `text` \{#agrag-common-data_models-record_view-RecordReply-text}

```python
text: str
```

## `total` \{#agrag-common-data_models-record_view-RecordReply-total}

```python
total: int
```

## `view_id` \{#agrag-common-data_models-record_view-RecordReply-view_id}

```python
view_id: str
```
