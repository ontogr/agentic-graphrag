---
title: agrag.ingestion.client_work.descriptions.list_pending_descriptions
sidebar_label: list_pending_descriptions
---

# `agrag.ingestion.client_work.descriptions.list_pending_descriptions` \{#agrag-ingestion-client_work-descriptions-list_pending_descriptions}

```python
list_pending_descriptions(graph_store:GraphStore, *, limit:int) -> list[PendingItem]
```

List entities whose joined description awaits a client summary.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
- **limit** (<code>int</code>) – Maximum number of entities to return.

**Returns:**

- <code>list\[[PendingItem](../../../common/data_models/client_enrichment/PendingItem.md)\]</code> – Items ordered by entity id, each carrying its distinct source texts.
