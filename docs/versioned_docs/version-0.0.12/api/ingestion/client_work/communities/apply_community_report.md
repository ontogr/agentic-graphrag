---
title: agrag.ingestion.client_work.communities.apply_community_report
sidebar_label: apply_community_report
---

# `agrag.ingestion.client_work.communities.apply_community_report` \{#agrag-ingestion-client_work-communities-apply_community_report}

```python
apply_community_report(graph_store:GraphStore, *, item_id:str, content_version:str, output:object, embedder:Embedder, schema:GraphSchema, vector_sync:VectorSync | None = None) -> ItemOutcome
```

Apply one client report and refresh the community embedding.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store holding the community.
- **item_id** (<code>str</code>) – Community id.
- **content_version** (<code>str</code>) – Version the client saw when it listed the item.
- **output** (<code>object</code>) – The client's result, validated here before any write.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Local embedder used for the refreshed report text.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – Active schema, used to rebuild the report's type context.
- **vector_sync** (<code>[VectorSync](../../vector_sync/VectorSync.md) | None</code>) – Mirrors the applied report into the external vector store
  when set.

**Returns:**

- <code>[ItemOutcome](../../../common/data_models/client_enrichment/ItemOutcome.md)</code> – The durable outcome for this item.
