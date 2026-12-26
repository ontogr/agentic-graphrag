---
title: agrag.evidence.grouped.search_records
sidebar_label: search_records
---

# `agrag.evidence.grouped.search_records` \{#agrag-evidence-grouped-search_records}

```python
search_records(view:EvidenceView, embedder:Embedder, query:str | None = None, *, view_id:str, scope:frozenset[str], routes:Iterable[DiscoveryRoute] = tuple(DiscoveryRoute), within:str | None = None, rows:int = DEFAULT_GROUP_ROWS, max_bytes:int | None = None, cursor:str | None = None, vector_store:VectorStore | None = None, reranker:Reranker | None = None, settings:RetrievalSettings | None = None) -> list[RecordGroup]
```

Return rows of entities, relationships, claims and passages for one question.

Every group has its own outcome and its own cursor. A group that fails or finds
nothing leaves the others as they are. Each group gets an equal share of the room
that the groups before it left.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gives the handles.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds the question and the texts without a stored vector. See
  `discover` for the cache that it needs.
- **query** (<code>str | None</code>) – The question, as it was asked.
- **view_id** (<code>str</code>) – The view id of the caller.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read now.
- **routes** (<code>Iterable\[[DiscoveryRoute](../../common/data_models/discovery/DiscoveryRoute.md)\]</code>) – The kinds of record to search.
- **within** (<code>str | None</code>) – The handle of a document. Only its passages, and what they state, are
  then read by the search. None searches the whole scope.
- **rows** (<code>int</code>) – The most rows of each group. A cursor keeps the number of its search.
- **max_bytes** (<code>int | None</code>) – The most bytes of the text of all groups, as JSON sends it. None
  sets no limit.
- **cursor** (<code>str | None</code>) – The `next_cursor` of one group of an earlier reply. It stands for the
  question, the kind and the document, so give none of them with it.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store of the passage search.
- **reranker** (<code>[Reranker](../rerank/Reranker.md) | None</code>) – Optional reranker of the passage search.
- **settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md) | None</code>) – Settings of the passage search.

**Returns:**

- <code>list\[[RecordGroup](../../common/data_models/record_view/RecordGroup.md)\]</code> – One group for each route, or the one group that a cursor continues.

**Raises:**

- <code>ValueError</code> – Not exactly one of `query` and `cursor` was given, `within`
  names no document that can be searched alone, or a limit is too small.
- <code>[ViewChangedError](../view/ViewChangedError.md)</code> – The view is another one, or what it shows changed.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is not of this view and operation, or the
  records changed.
