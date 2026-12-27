---
title: agrag.evidence.reader.EvidenceReader
sidebar_label: EvidenceReader
---

# `agrag.evidence.reader.EvidenceReader` \{#agrag-evidence-reader-EvidenceReader}

```python
EvidenceReader(store:GraphStore, embedder:Embedder, *, document_scope:frozenset[str], timeout_seconds:float = DEFAULT_REQUEST_DEADLINE_SECONDS, reply_bytes:int = DEFAULT_REPLY_BYTES, vector_store:VectorStore | None = None, reranker:Reranker | None = None, retrieval_settings:RetrievalSettings | None = None) -> None
```

Answer retrieval calls from one view of the graph.

The reader is bound to one document scope and one set of limits, so a caller
creates one reader for each session or run.

**Functions:**

- [**evidence_id_of**](#agrag-evidence-reader-EvidenceReader-evidence_id_of) – Return the evidence id of an S or P handle of the current view.
- [**find_path**](#agrag-evidence-reader-EvidenceReader-find_path) – Find the shortest chains between two entities.
- [**get_started**](#agrag-evidence-reader-EvidenceReader-get_started) – Return the guide and the schema of the active graph, one part at a time.
- [**list_neighbors**](#agrag-evidence-reader-EvidenceReader-list_neighbors) – List the stored links of known records.
- [**open_ids**](#agrag-evidence-reader-EvidenceReader-open_ids) – Open records and original text by id.
- [**search**](#agrag-evidence-reader-EvidenceReader-search) – Search the chosen kinds of record independently.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds questions and relation texts. A plain embedder is
  wrapped in a `CachedEmbedder`.
- **document_scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read.
- **timeout_seconds** (<code>float</code>) – The timeout of each read of the graph.
- **reply_bytes** (<code>int</code>) – The bytes of one reply, status lines included.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store of the passage search.
- **reranker** (<code>[Reranker](../rerank/Reranker.md) | None</code>) – Optional reranker of the passage search.
- **retrieval_settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md) | None</code>) – Settings of the passage search. Defaults to the
  default settings.

## `evidence_id_of` \{#agrag-evidence-reader-EvidenceReader-evidence_id_of}

```python
evidence_id_of(handle:str) -> str | None
```

Return the evidence id of an S or P handle of the current view.

**Parameters:**

- **handle** (<code>str</code>) – A handle of this reader. A handle of an earlier view, or of any
  other kind of record, has no evidence id. A handle of a row that was
  cut from a reply has one, so check the reply text to know whether a
  caller saw it.

**Returns:**

- <code>str | None</code> – The `ev1:` id of the span or passage, or None.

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
get_started(cursor:str | None = None) -> PageReply
```

Return the guide and the schema of the active graph, one part at a time.

**Parameters:**

- **cursor** (<code>str | None</code>) – The cursor of an earlier part. Omit it for the first part.

**Returns:**

- <code>[PageReply](PageReply.md)</code> – The part of the guide and schema, with the status that says whether more
- <code>[PageReply](PageReply.md)</code> – follows.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.

## `list_neighbors` \{#agrag-evidence-reader-EvidenceReader-list_neighbors}

```python
list_neighbors(ids:Sequence[str] | None = None, *, kind:ConnectionKind | None = None, relation:str | None = None, cursor:str | None = None) -> PageReply
```

List the stored links of known records.

**Parameters:**

- **ids** (<code>Sequence\[str\] | None</code>) – Ids from any reply. Omit them with a cursor.
- **kind** (<code>[ConnectionKind](../contract/ConnectionKind.md) | None</code>) – List only this kind of linked record.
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
- **scope** (<code>[SourceWindow](../contract/SourceWindow.md) | None</code>) – For S and P only. `window` adds one sentence on each side of an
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
search(query:str | None = None, *, target:SearchTarget = 'graph', within:str | None = None, cursor:str | None = None) -> SearchReply
```

Search the chosen kinds of record independently.

**Parameters:**

- **query** (<code>str | None</code>) – Words, a name or an id. Omit it with a cursor.
- **target** (<code>[SearchTarget](../contract/SearchTarget.md)</code>) – The kinds of record to search. `graph` gives entities,
  relationships and claims, and any other value gives that kind only.
- **within** (<code>str | None</code>) – A D id, to search only that document.
- **cursor** (<code>str | None</code>) – The cursor of an earlier search. Give it alone.

**Returns:**

- <code>[SearchReply](SearchReply.md)</code> – The groups of the search, one for each kind, with their status.

**Raises:**

- <code>[ReadError](ReadError.md)</code> – The call cannot be answered.
