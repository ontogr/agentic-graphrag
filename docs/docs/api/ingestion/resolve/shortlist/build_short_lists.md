---
title: agrag.ingestion.resolve.shortlist.build_short_lists
sidebar_label: build_short_lists
---

# `agrag.ingestion.resolve.shortlist.build_short_lists` \{#agrag-ingestion-resolve-shortlist-build_short_lists}

```python
build_short_lists(entities:Sequence[Entity], *, graph_store:GraphStore, embedder:Embedder, vector_store:VectorStore | None = None, pool:Sequence[Entity] | None = None, waiting:Collection[str]) -> ShortLists
```

List the similar entities of the same type for each entity.

A search picks names: the first three distinct names of the full-text hits
and the first three distinct names by name similarity. Every stored entity
with one of these names is listed, also when the search did not return it.
Entities of the same group as the asking entity, pairs stopped by the name
gate or a keep apart block, pairs whose answer was a match or no match, and
all but one entity of each group are left out. Entities that an alias of the
asking group names, or whose alias names the asking entity, are listed as
well. The rest are ordered by similarity, then name, then id. A pair with a
pending question is listed again. A pair is listed once, for the entity that
comes first.

**Parameters:**

- **entities** (<code>Sequence\[[Entity](../../../common/data_models/entity/Entity-ref.md)\]</code>) – The entities that ask.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Where the entities live.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Embeds names.
- **vector_store** (<code>[VectorStore](../../../vectordb/base/VectorStore.md) | None</code>) – External dense index. None uses the graph's index.
- **pool** (<code>Sequence\[[Entity](../../../common/data_models/entity/Entity-ref.md)\] | None</code>) – When set, candidates come only from these entities, and pairs that
  are matched or already answered are listed again. When None, the
  candidates are the entities that carry the picked names.
- **waiting** (<code>Collection\[str\]</code>) – Keys of documents whose mentions are left out.

**Returns:**

- <code>[ShortLists](ShortLists.md)</code> – The questions and the failed searches.
