---
title: agrag.ingestion.client_work.matches.apply_match_answer
sidebar_label: apply_match_answer
---

# `agrag.ingestion.client_work.matches.apply_match_answer` \{#agrag-ingestion-client_work-matches-apply_match_answer}

```python
apply_match_answer(graph_store:GraphStore, *, item_id:str, content_version_seen:str, output:object, schema:GraphSchema, embedder:Embedder, vector_sync:VectorSync | None = None) -> ItemOutcome
```

Apply one client answer to the question of one entity.

A chosen candidate is matched, and a keep apart block still refuses it. A
candidate that was not chosen is only marked as asked, and an active match
with it is deactivated.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store holding the question and its entities.
- **item_id** (<code>str</code>) – The asking entity's id.
- **content_version_seen** (<code>str</code>) – Version the client saw when it listed the item.
- **output** (<code>object</code>) – The client's result, validated here before any write.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – Active schema, used when rebuilding a resolved entity.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Embeds the rebuilt resolved entities after the graph write.
- **vector_sync** (<code>[VectorSync](../../vector_sync/VectorSync.md) | None</code>) – Synchronizes external vectors and removes replaced vectors.

**Returns:**

- <code>[ItemOutcome](../../../common/data_models/client_enrichment/ItemOutcome.md)</code> – The durable outcome for this item.
