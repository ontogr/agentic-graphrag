---
title: agrag.evidence.record_text.row_documents
sidebar_label: row_documents
---

# `agrag.evidence.record_text.row_documents` \{#agrag-evidence-record_text-row_documents}

```python
row_documents(view:EvidenceView, record:Record) -> tuple[str, ...]
```

Return the documents that the row of a record shows without a document handle.

Only an entity row names its passages by no handle, so every document behind
its support counts. An entity with no visible support can still have a row,
when its only passages are superseded. Such a row names no document, so every
document of the view counts.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that holds the documents.
- **record** (<code>[Record](Record.md)</code>) – The record that the row shows.

**Returns:**

- <code>tuple\[str, ...\]</code> – The document keys, in the order of the support. Empty for other records.
