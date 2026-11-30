---
title: agrag.ingestion.client_work.descriptions.apply_description_summary
sidebar_label: apply_description_summary
---

# `agrag.ingestion.client_work.descriptions.apply_description_summary` \{#agrag-ingestion-client_work-descriptions-apply_description_summary}

```python
apply_description_summary(graph_store:GraphStore, *, item_id:str, content_version:str, output:object, embedder:Embedder, vector_sync:VectorSync | None = None) -> ItemOutcome
```

Apply a summary against its exact sources, then re-embed the entity.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store holding the entity.
- **item_id** (<code>str</code>) – Entity id.
- **content_version** (<code>str</code>) – Version the client saw when it listed the item.
- **output** (<code>object</code>) – The client's result, validated here before any write.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Local embedder used for the refreshed embedding text.
- **vector_sync** (<code>[VectorSync](../../vector_sync/VectorSync.md) | None</code>) – Mirrors the applied summary into the external vector store
  when set.

**Returns:**

- <code>[ItemOutcome](../../../common/data_models/client_enrichment/ItemOutcome.md)</code> – The durable outcome for this item.
