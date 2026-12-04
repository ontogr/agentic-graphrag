---
title: agrag.ingestion.client_work.matches.list_pending_matches
sidebar_label: list_pending_matches
---

# `agrag.ingestion.client_work.matches.list_pending_matches` \{#agrag-ingestion-client_work-matches-list_pending_matches}

```python
list_pending_matches(graph_store:GraphStore, *, limit:int) -> list[PendingItem]
```

List pending pairs with their input and content version.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
- **limit** (<code>int</code>) – Maximum number of pairs to return.

**Returns:**

- <code>list\[[PendingItem](../../../common/data_models/client_enrichment/PendingItem.md)\]</code> – Items ordered by stored similarity, highest first.
