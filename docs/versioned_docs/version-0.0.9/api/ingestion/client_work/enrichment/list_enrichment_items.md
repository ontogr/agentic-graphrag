---
title: agrag.ingestion.client_work.enrichment.list_enrichment_items
sidebar_label: list_enrichment_items
---

# `agrag.ingestion.client_work.enrichment.list_enrichment_items` \{#agrag-ingestion-client_work-enrichment-list_enrichment_items}

```python
list_enrichment_items(kind:str, graph_store:GraphStore, *, limit:int, schema:GraphSchema | None = None) -> list[PendingItem]
```

List pending items for one enrichment kind.

**Parameters:**

- **kind** (<code>str</code>) – One of the three enrichment kind names.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
- **limit** (<code>int</code>) – Maximum number of items.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md) | None</code>) – Required for community reports, unused by the other kinds.

**Returns:**

- <code>list\[[PendingItem](../../../common/data_models/client_enrichment/PendingItem.md)\]</code> – Items with an id, content version and input.
