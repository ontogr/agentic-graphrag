---
title: agrag.ingestion.resolve.shortlist.build_short_lists
sidebar_label: build_short_lists
---

# `agrag.ingestion.resolve.shortlist.build_short_lists` \{#agrag-ingestion-resolve-shortlist-build_short_lists}

```python
build_short_lists(entities:Sequence[Entity], *, graph_store:GraphStore, embedder:Embedder, vector_store:VectorStore | None = None, pool:Sequence[Entity] | None = None) -> ShortLists
```

List the similar entities of the same type for each entity.

A search list holds the first three full-text hits on the name and the first
three by name similarity, after leaving out entities of the same group, pairs
stopped by the name gate or a keep apart block, and pairs already answered. A
pair with a pending question is listed again. A pair is listed once, for the
entity that comes first.

**Parameters:**

- **entities** (<code>Sequence\[[Entity](../../../common/data_models/entity/Entity-ref.md)\]</code>) – The entities that ask.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Where the entities live.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Embeds names.
- **vector_store** (<code>[VectorStore](../../../vectordb/base/VectorStore.md) | None</code>) – External dense index. None uses the graph's index.
- **pool** (<code>Sequence\[[Entity](../../../common/data_models/entity/Entity-ref.md)\] | None</code>) – When set, candidates come only from these entities, and pairs that
  are matched or already answered are listed again.

**Returns:**

- <code>[ShortLists](ShortLists.md)</code> – The questions, the near-identical matches and the failed searches.
