---
title: agrag.evidence.reader.PageReply
sidebar_label: PageReply
---

# `agrag.evidence.reader.PageReply` \{#agrag-evidence-reader-PageReply}

```python
PageReply(view:EvidenceView, text:str, records:RecordReply) -> None
```

A reply that lists records, with the view that its ids belong to.

**Attributes:**

- [**view**](#agrag-evidence-reader-PageReply-view) (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that the reply belongs to.
- [**text**](#agrag-evidence-reader-PageReply-text) (<code>str</code>) – The reply as shown to a caller, with its status line.
- [**records**](#agrag-evidence-reader-PageReply-records) (<code>[RecordReply](../../common/data_models/record_view/RecordReply.md)</code>) – The delivered records of the reply.

## `records` \{#agrag-evidence-reader-PageReply-records}

```python
records: RecordReply
```

## `text` \{#agrag-evidence-reader-PageReply-text}

```python
text: str
```

## `view` \{#agrag-evidence-reader-PageReply-view}

```python
view: EvidenceView
```
