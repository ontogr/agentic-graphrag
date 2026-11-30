---
title: agrag.ingestion.client_work.enrichment.apply_enrichment_item
sidebar_label: apply_enrichment_item
---

# `agrag.ingestion.client_work.enrichment.apply_enrichment_item` \{#agrag-ingestion-client_work-enrichment-apply_enrichment_item}

```python
apply_enrichment_item(kind:str, graph_store:GraphStore, *, item_id:str, content_version:str, output:object, schema:GraphSchema | None = None, embedder:Embedder | None = None, vector_sync:VectorSync | None = None) -> ItemOutcome
```

Apply one client result for an enrichment kind.

**Parameters:**

- **kind** (<code>str</code>) – One of the three enrichment kind names.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store holding the item.
- **item_id** (<code>str</code>) – The id the client received in its pending batch.
- **content_version** (<code>str</code>) – The version the client received for that item.
- **output** (<code>object</code>) – The client's result.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md) | None</code>) – Required for match and community work.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md) | None</code>) – Required for description and community work.
- **vector_sync** (<code>[VectorSync](../../vector_sync/VectorSync.md) | None</code>) – Mirrors applied descriptions and reports into the external
  vector store when set.

**Returns:**

- <code>[ItemOutcome](../../../common/data_models/client_enrichment/ItemOutcome.md)</code> – The durable outcome for the item.
