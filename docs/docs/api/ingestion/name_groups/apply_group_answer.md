---
title: agrag.ingestion.name_groups.apply_group_answer
sidebar_label: apply_group_answer
---

# `agrag.ingestion.name_groups.apply_group_answer` \{#agrag-ingestion-name_groups-apply_group_answer}

```python
apply_group_answer(graph_store:GraphStore, *, item_id:str, content_version_seen:str, output:object, schema:GraphSchema, embedder:Embedder, vector_sync:VectorSync | None = None, comparator:str = 'client') -> ItemOutcome
```

Apply one answer to a question about equal or similar names.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where the mentions live.
- **item_id** (<code>str</code>) – The question's id.
- **content_version_seen** (<code>str</code>) – The version the answer was given for.
- **output** (<code>object</code>) – The answer, as the client or the server model sends it.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Active schema, used to rebuild the joined entities.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds the rebuilt entities.
- **vector_sync** (<code>[VectorSync](../vector_sync/VectorSync.md) | None</code>) – Synchronizes external vectors when set.
- **comparator** (<code>str</code>) – Stored on each match as what decided it.

**Returns:**

- <code>[ItemOutcome](../../common/data_models/client_enrichment/ItemOutcome.md)</code> – The durable outcome. An answer to a question that is no longer open changes
- <code>[ItemOutcome](../../common/data_models/client_enrichment/ItemOutcome.md)</code> – nothing.
