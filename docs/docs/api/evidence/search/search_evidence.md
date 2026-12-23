---
title: agrag.evidence.search.search_evidence
sidebar_label: search_evidence
---

# `agrag.evidence.search.search_evidence` \{#agrag-evidence-search-search_evidence}

```python
search_evidence(store:GraphStore, embedder:Embedder, query:str, *, mode:EvidenceSearchMode = EvidenceSearchMode.HYBRID, limit:int = DEFAULT_SEARCH_LIMIT, cursor:str | None = None, scope:frozenset[str], vector_store:VectorStore | None = None, reranker:Reranker | None = None, settings:RetrievalSettings | None = None, timeout:float | None = None) -> EvidenceSearchResult
```

Find up to `limit` visible passages that match a query.

The lexical leg matches the words of the query against chunk text. The
semantic leg embeds the query and searches the chunk embeddings. The hybrid
mode runs both and fuses them, or delegates fusion to an external store.
Every mode reads each index once, at the same candidate depth for every
limit. Passages with equal scores are ordered by evidence id before a page
is cut and before fusion, so a smaller limit gives the start of the same
ranking. In hybrid mode with an external store, passages with equal scores
keep the order the store returned.

The tie rule covers only the candidates that were read. When equal scores
cross the candidate ceiling, the index chooses which of them it returns.

`next_cursor` continues the ranking with any limit. Each page runs the
whole search again, and is returned only when the ranked passages, their
order and their document versions are unchanged.

Hybrid mode with a reranker reorders the top fused hits with the
cross-encoder, and lexical and semantic modes never rerank. Search returns
status `index_not_ready` when a needed index or external collection is
missing. It returns `empty_scope` without searching when `scope` is
empty.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to search.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds the query for the semantic leg. The lexical leg does not
  use it.
- **query** (<code>str</code>) – The query text. Lucene syntax is not applied: each word is
  searched as a plain term.
- **mode** (<code>[EvidenceSearchMode](../../common/data_models/evidence/EvidenceSearchMode.md)</code>) – Which legs to run.
- **limit** (<code>int</code>) – The most hits to return. Must be positive.
- **cursor** (<code>str | None</code>) – The `next_cursor` of an earlier result for the same query, mode
  and scope. None starts at the best passage.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that may be searched.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store. Placement is not validated
  by this function.
- **reranker** (<code>[Reranker](../rerank/Reranker.md) | None</code>) – Scores passage texts against the query to reorder the top
  fused hits of hybrid mode. None runs hybrid search without rerank.
- **settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md) | None</code>) – Fusion and rerank configuration. None uses the defaults.
- **timeout** (<code>float | None</code>) – Server-side transaction timeout in seconds for each store read.
  None uses the server's default.

**Returns:**

- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – The hits, best first, with the status, truncation flag, index state and
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – any failed legs. `has_more` says whether the search found visible
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – passages that rank after these hits, and `coverage` says how far the index
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – candidates were read. A result that stopped before reading an index has
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – coverage `unknown`. A failed rerank stage is recorded in the failures
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – and leaves the status and the fused order unchanged. A failed run status
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – read is recorded in the failures and leaves the status and the hits
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – unchanged, with `run` set to None. A search with a cursor that stops
- <code>[EvidenceSearchResult](../../common/data_models/evidence/EvidenceSearchResult.md)</code> – early or fails returns the same result as one without a cursor.

**Raises:**

- <code>ValueError</code> – `limit` is not positive.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is malformed, belongs to another query,
  mode or scope, or the ranked passages, their order or their document
  versions changed since it was written. A leg or rerank that fails on
  one page makes the cursor stale only when it changes those. Otherwise
  the page is returned with the failure in `failures`.
