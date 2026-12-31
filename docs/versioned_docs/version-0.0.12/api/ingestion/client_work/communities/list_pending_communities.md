---
title: agrag.ingestion.client_work.communities.list_pending_communities
sidebar_label: list_pending_communities
---

# `agrag.ingestion.client_work.communities.list_pending_communities` \{#agrag-ingestion-client_work-communities-list_pending_communities}

```python
list_pending_communities(graph_store:GraphStore, *, limit:int, schema:GraphSchema) -> list[PendingItem]
```

List communities whose report a client should write.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
- **limit** (<code>int</code>) – Maximum number of communities to return.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – Active schema, used to build the report's type context.

**Returns:**

- <code>list\[[PendingItem](../../../common/data_models/client_enrichment/PendingItem.md)\]</code> – Items ordered by community id.
