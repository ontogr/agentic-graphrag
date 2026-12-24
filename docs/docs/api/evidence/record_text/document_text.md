---
title: agrag.evidence.record_text.document_text
sidebar_label: document_text
---

# `agrag.evidence.record_text.document_text` \{#agrag-evidence-record_text-document_text}

```python
document_text(view:EvidenceView, document:ViewDocument, passages:Sequence[Chunk]) -> str
```

Return what is stored about the current version of a document.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gives the handles.
- **document** (<code>[ViewDocument](../view/ViewDocument.md)</code>) – The document.
- **passages** (<code>Sequence\[[Chunk](../../common/data_models/chunk/Chunk-ref.md)\]</code>) – Its current passages, in reading order.

**Returns:**

- <code>str</code> – The stored fields, and the address and headings of each passage.
