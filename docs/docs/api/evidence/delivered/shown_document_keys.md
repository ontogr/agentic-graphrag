---
title: agrag.evidence.delivered.shown_document_keys
sidebar_label: shown_document_keys
---

# `agrag.evidence.delivered.shown_document_keys` \{#agrag-evidence-delivered-shown_document_keys}

```python
shown_document_keys(view:EvidenceView, texts:Iterable[str], items:Iterable[ReplyItem]) -> set[str]
```

Return the keys of the documents that a reply shows.

A document shows through its D handle in the text. A row that names no handle
for its documents lists them on its item instead.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gave the handles of the text.
- **texts** (<code>Iterable\[str\]</code>) – The text of the reply, one entry for each group.
- **items** (<code>Iterable\[[ReplyItem](../../common/data_models/record_view/ReplyItem.md)\]</code>) – The items of the reply.

**Returns:**

- <code>set\[str\]</code> – The document keys that the reply shows.
