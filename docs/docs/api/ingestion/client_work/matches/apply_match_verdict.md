---
title: agrag.ingestion.client_work.matches.apply_match_verdict
sidebar_label: apply_match_verdict
---

# `agrag.ingestion.client_work.matches.apply_match_verdict` \{#agrag-ingestion-client_work-matches-apply_match_verdict}

```python
apply_match_verdict(graph_store:GraphStore, *, item_id:str, content_version:str, output:object, schema:GraphSchema, embedder:Embedder, vector_sync:VectorSync | None = None) -> ItemOutcome
```

Apply one client verdict, preserving any existing keep apart block.

A `match` goes through the shared match writer, so a pair that would
join blocked groups is still refused. A `no_match` records a model
block. An `uncertain` verdict only closes the item.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store holding the pair and its entities.
- **item_id** (<code>str</code>) – Stored pair id.
- **content_version** (<code>str</code>) – Version the client saw when it listed the item.
- **output** (<code>object</code>) – The client's result, validated here before any write.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – Active schema, used when rebuilding a resolved entity.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Embeds the rebuilt resolved entities after the graph write.
- **vector_sync** (<code>[VectorSync](../../vector_sync/VectorSync.md) | None</code>) – Synchronizes external vectors and removes replaced vectors.

**Returns:**

- <code>[ItemOutcome](../../../common/data_models/client_enrichment/ItemOutcome.md)</code> – The durable outcome for this item.
