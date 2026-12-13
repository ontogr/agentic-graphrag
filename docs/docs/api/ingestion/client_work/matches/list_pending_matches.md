---
title: agrag.ingestion.client_work.matches.list_pending_matches
sidebar_label: list_pending_matches
---

# `agrag.ingestion.client_work.matches.list_pending_matches` \{#agrag-ingestion-client_work-matches-list_pending_matches}

```python
list_pending_matches(graph_store:GraphStore, *, limit:int, schema:GraphSchema) -> list[PendingItem]
```

List pending questions with their input and content version.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
- **limit** (<code>int</code>) – Maximum number of questions to return.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – Names the type each entity is shown as.

**Returns:**

- <code>list\[[PendingItem](../../../common/data_models/client_enrichment/PendingItem.md)\]</code> – One item per asking entity, the most similar candidates first.
