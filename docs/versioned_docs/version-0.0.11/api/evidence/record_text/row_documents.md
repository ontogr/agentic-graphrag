---
title: agrag.evidence.record_text.row_documents
sidebar_label: row_documents
---

# `agrag.evidence.record_text.row_documents` \{#agrag-evidence-record_text-row_documents}

```python
row_documents(view:EvidenceView, record:Record) -> tuple[str, ...]
```

Return the documents that the row of a record shows.

A row names a document by a handle that can come after the cut of a piece. The
reply lists these keys on the item, so the document is remembered even when its
handle is not delivered. An entity with no visible support can still have a row,
when its only passages are superseded. Such a row names no document, so every
document of the view counts.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that holds the documents.
- **record** (<code>[Record](Record.md)</code>) – The record that the row shows.

**Returns:**

- <code>str</code> – The document keys, in the order of the support or of the row. Empty for a
- <code>...</code> – document, whose row starts with its own handle.
