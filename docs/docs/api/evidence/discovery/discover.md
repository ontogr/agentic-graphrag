---
title: agrag.evidence.discovery.discover
sidebar_label: discover
---

# `agrag.evidence.discovery.discover` \{#agrag-evidence-discovery-discover}

```python
discover(store:GraphStore, embedder:Embedder, query:str, *, scope:frozenset[str], routes:Collection[DiscoveryRoute] = tuple(DiscoveryRoute), limit:int | None = DEFAULT_SEARCH_LIMIT, passage_limit:int = DEFAULT_SEARCH_LIMIT, cursor:str | None = None, vector_store:VectorStore | None = None, reranker:Reranker | None = None, settings:RetrievalSettings | None = None, timeout:float | None = None) -> DiscoveryResult
```

Run the requested routes for one question and return each result separately.

Entities are ranked by exact name or alias, by words and by meaning. Relations
are ranked by words and by meaning over four separate texts: the end names, the
typed ends with their direction, the schema's meaning of the type, and the
supporting quote. Claims are ranked by words and by meaning over their text.
Passages come from `search_evidence` as it is.

A stored vector is used only for the text the search needs. Entity and claim
vectors come from `vector_store` when one is given. Relation texts come from
the graph when no `vector_store` is given. The embedder makes every other text,
so with `vector_store` pass a caching embedder that holds about four texts for
each relation in scope, and more for a symmetric one.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds the question, and the texts without a stored vector. A
  plain embedder is wrapped in a `CachedEmbedder`.
- **query** (<code>str</code>) – The question.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **routes** (<code>Collection\[[DiscoveryRoute](../../common/data_models/discovery/DiscoveryRoute.md)\]</code>) – The routes to run.
- **limit** (<code>int | None</code>) – The most hits in each graph list. None returns every match.
- **passage_limit** (<code>int</code>) – The most passages. The passage result says whether more
  follow and gives the cursor for `search_evidence`.
- **cursor** (<code>str | None</code>) – The `next_cursor` of a graph list of an earlier result for the same
  question and scope. Only that list is read on, with any limit. A cursor
  of the passage result belongs to `search_evidence`.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store. It holds the vectors of the
  entities and claims, and the passage search reads its chunks.
- **reranker** (<code>[Reranker](../rerank/Reranker.md) | None</code>) – Optional reranker of the passage search.
- **settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md) | None</code>) – Settings of the passage search.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>[DiscoveryResult](../../common/data_models/discovery/DiscoveryResult.md)</code> – One result for each requested route. A failure is reported in the route or
- <code>[DiscoveryResult](../../common/data_models/discovery/DiscoveryResult.md)</code> – the list it happened in.

**Raises:**

- <code>ValueError</code> – The question is blank, or a limit is not positive.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is malformed, belongs to no list of the call,
  or names a list whose records or order changed.
