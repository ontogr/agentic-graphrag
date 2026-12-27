---
title: agrag.evidence.reader.EvidenceReader
sidebar_label: EvidenceReader
---

# `agrag.evidence.reader.EvidenceReader` \{#agrag-evidence-reader-EvidenceReader}

```python
EvidenceReader(store:GraphStore, embedder:Embedder, *, document_scope:frozenset[str], timeout_seconds:float, max_bytes:int, vector_store:VectorStore | None, reranker:Reranker | None, retrieval_settings:RetrievalSettings) -> None
```

Answer retrieval calls from one view of the graph.

The reader is bound to one document scope and one set of limits, so a caller
creates one reader for each session or run.

**Functions:**

- [**find_path**](#agrag-evidence-reader-EvidenceReader-find_path) – Find the shortest chains between two entities.
- [**get_started**](#agrag-evidence-reader-EvidenceReader-get_started) – Return the guide and the schema of the active graph, one part at a time.
- [**list_neighbors**](#agrag-evidence-reader-EvidenceReader-list_neighbors) – List the stored links of known records.
- [**open_ids**](#agrag-evidence-reader-EvidenceReader-open_ids) – Open records and original text by id.
- [**search**](#agrag-evidence-reader-EvidenceReader-search) – Search the chosen kinds of record independently.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds questions and relation texts. It should cache them.
- **document_scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read.
- **timeout_seconds** (<code>float</code>) – The timeout of each read of the graph.
- **max_bytes** (<code>int</code>) – The bytes that the text of one reply may take.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store of the passage search.
- **reranker** (<code>[Reranker](../rerank/Reranker.md) | None</code>) – Optional reranker of the passage search.
- **retrieval_settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md)</code>) – Settings of the passage search.

## `find_path` \{#agrag-evidence-reader-EvidenceReader-find_path}

```python
find_path(start:str | None = None, end:str | None = None, *, cursor:str | None = None) -> PageReply
```

Find the shortest chains between two entities.

**Parameters:**

- **start** (<code>str | None</code>) – The E id of one end. Give it with `end`, or use a cursor.
- **end** (<code>str | None</code>) – The E id of the other end.
- **cursor** (<code>str | None</code>) – The cursor of an earlier reply. Give it alone.

**Returns:**

- <code>[PageReply](PageReply.md)</code> – The chains of the reply, with its status.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.

## `get_started` \{#agrag-evidence-reader-EvidenceReader-get_started}

```python
get_started(cursor:str | None = None) -> str
```

Return the guide and the schema of the active graph, one part at a time.

**Parameters:**

- **cursor** (<code>str | None</code>) – The cursor of an earlier part. Omit it for the first part.

**Returns:**

- <code>str</code> – The part of the guide and schema, with the status that says whether more
- <code>str</code> – follows.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.

## `list_neighbors` \{#agrag-evidence-reader-EvidenceReader-list_neighbors}

```python
list_neighbors(ids:Sequence[str] | None = None, *, kind:ConnectionKind | None = None, relation:str | None = None, cursor:str | None = None) -> PageReply
```

List the stored links of known records.

**Parameters:**

- **ids** (<code>Sequence\[str\] | None</code>) – Ids from any reply. Omit them with a cursor.
- **kind** (<code>[ConnectionKind](ConnectionKind.md) | None</code>) – List only this kind of linked record.
- **relation** (<code>str | None</code>) – List only relationships of this type, as TYPE.
- **cursor** (<code>str | None</code>) – The cursor of an earlier reply. Give it alone.

**Returns:**

- <code>[PageReply](PageReply.md)</code> – The linked records of the reply, with its status.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.

## `open_ids` \{#agrag-evidence-reader-EvidenceReader-open_ids}

```python
open_ids(ids:Sequence[str] | None = None, *, scope:SourceWindow | None = None, cursor:str | None = None) -> PageReply
```

Open records and original text by id.

**Parameters:**

- **ids** (<code>Sequence\[str\] | None</code>) – Ids from any reply, or `ev1:` ids. Omit them with a cursor.
- **scope** (<code>[SourceWindow](SourceWindow.md) | None</code>) – For S and P only. `window` adds one sentence on each side of an
  S. `passage` gives the whole passage, and `previous` and `next`
  the passage beside it. Without it, S gives the cited words and P the
  whole passage.
- **cursor** (<code>str | None</code>) – The cursor of an earlier reply. Give it alone.

**Returns:**

- <code>[PageReply](PageReply.md)</code> – The records of the reply, with its status.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.

## `search` \{#agrag-evidence-reader-EvidenceReader-search}

```python
search(query:str | None, *, target:SearchTarget = 'graph', within:str | None = None, cursor:str | None = None) -> SearchReply
```

Search the chosen kinds of record independently.

**Parameters:**

- **query** (<code>str | None</code>) – Words, a name or an id. Omit it with a cursor.
- **target** (<code>[SearchTarget](SearchTarget.md)</code>) – The kinds of record to search. `graph` gives entities,
  relationships and claims, and any other value gives that kind only.
- **within** (<code>str | None</code>) – A D id, to search only that document.
- **cursor** (<code>str | None</code>) – The cursor of an earlier search. Give it alone.

**Returns:**

- <code>[SearchReply](SearchReply.md)</code> – The groups of the search, one for each kind, with their status.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.
