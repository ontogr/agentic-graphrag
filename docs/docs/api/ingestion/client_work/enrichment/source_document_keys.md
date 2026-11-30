---
title: agrag.ingestion.client_work.enrichment.source_document_keys
sidebar_label: source_document_keys
---

# `agrag.ingestion.client_work.enrichment.source_document_keys` \{#agrag-ingestion-client_work-enrichment-source_document_keys}

```python
source_document_keys(kind:str, graph_store:GraphStore, item:Mapping[str, object]) -> frozenset[str]
```

Return the document keys an item derives from.

A caller with a narrow document scope can refuse an item whose sources
are outside that scope instead of applying work across documents.

**Parameters:**

- **kind** (<code>str</code>) – One of the three enrichment kind names.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
- **item** (<code>Mapping\[str, object\]</code>) – A listed item with an `item_id`.

**Returns:**

- <code>frozenset\[str\]</code> – Distinct document keys backing the item.
