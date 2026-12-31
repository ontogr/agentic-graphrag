---
title: agrag.common.data_models.chunk.Chunk
sidebar_label: Chunk
---

# `agrag.common.data_models.chunk.Chunk` \{#agrag-common-data_models-chunk-Chunk}

Bases: <code>[DataPoint](../data_point/DataPoint.md)</code>

One retrieval-sized piece of a Document.

**Attributes:**

- [**document_node_id**](#agrag-common-data_models-chunk-Chunk-document_node_id) (<code>UUID</code>) – The id of the persisted Document graph node this chunk
  belongs to (see `Document.node_id_for`). It stays stable across
  content versions of the same logical document. Per-version
  identity lives in `Chunk.id` instead.
- [**content_hash**](#agrag-common-data_models-chunk-Chunk-content_hash) (<code>str</code>) – The content hash of the document version this chunk was
  cut from, as a 64-character lowercase hexadecimal SHA-256 digest. It
  stays on the chunk after the document changes, so a superseded chunk
  still names the text it came from.
- [**index**](#agrag-common-data_models-chunk-Chunk-index) (<code>int</code>) – The position of the chunk within its document, from 0.
- [**text**](#agrag-common-data_models-chunk-Chunk-text) (<code>str</code>) – The chunk text, including any headings placed inline.
- [**body_text**](#agrag-common-data_models-chunk-Chunk-body_text) (<code>str</code>) – The text aligned to the provenance offsets. It includes any
  heading that falls inside that range and omits headings placed before
  it. Defaults to `text` when no heading was placed inline.
- [**provenance**](#agrag-common-data_models-chunk-Chunk-provenance) (<code>[TextProvenance](../provenance/TextProvenance.md) | [PageProvenance](../provenance/PageProvenance.md)</code>) – The location of this chunk in its source. A text source gives
  character offsets. A source with page layout gives pages and boxes, and
  a source with neither gives no page spans.
- [**heading_path**](#agrag-common-data_models-chunk-Chunk-heading_path) (<code>list\[str\]</code>) – The headings that contain this chunk, from outermost to
  innermost. Empty for a chunk with no heading above it.
- [**content_kind**](#agrag-common-data_models-chunk-Chunk-content_kind) (<code>Literal['text', 'table']</code>) – `"text"` for a chunk of running text and `"table"` for a
  chunk made from a table.
- [**chunker**](#agrag-common-data_models-chunk-Chunk-chunker) (<code>str | None</code>) – The name of the chunker that made this chunk. `None` for a chunk
  written before chunkers were recorded.
- [**chunker_hash**](#agrag-common-data_models-chunk-Chunk-chunker_hash) (<code>str | None</code>) – The fingerprint of the settings of the chunker that made this
  chunk. `None` for a chunk written before chunkers were recorded.
- [**schema_fingerprint**](#agrag-common-data_models-chunk-Chunk-schema_fingerprint) (<code>str | None</code>) – The structure hash of the schema of the run that made
  this chunk. `None` for a chunk written before runs were recorded.
- [**extraction_fingerprint**](#agrag-common-data_models-chunk-Chunk-extraction_fingerprint) (<code>str | None</code>) – The hash of the descriptions, extraction settings
  and model name of that run. `None` for the same chunks.
- [**section_ids**](#agrag-common-data_models-chunk-Chunk-section_ids) (<code>list\[UUID\]</code>) – The node ids of the sections whose text the chunk holds, in
  reading order. Empty for a document with no sections.
- [**llm_work**](#agrag-common-data_models-chunk-Chunk-llm_work) (<code>[ChunkLlmWork](../client_work/ChunkLlmWork.md) | None</code>) – The language work recorded on the chunk in client mode.
  `None` for a chunk written in another mode or one with no work.

**Functions:**

- [**from_node**](#agrag-common-data_models-chunk-Chunk-from_node) – Build a Chunk from the flat properties of a stored Chunk node.
- [**section_label**](#agrag-common-data_models-chunk-Chunk-section_label) – Return the heading path as one line, or `None` when the path is empty.
- [**to_node_record**](#agrag-common-data_models-chunk-Chunk-to_node_record) – Return this chunk as a GraphStore write record.

## `body_text` \{#agrag-common-data_models-chunk-Chunk-body_text}

```python
body_text: str = ''
```

## `chunker` \{#agrag-common-data_models-chunk-Chunk-chunker}

```python
chunker: str | None = None
```

## `chunker_hash` \{#agrag-common-data_models-chunk-Chunk-chunker_hash}

```python
chunker_hash: str | None = None
```

## `content_hash` \{#agrag-common-data_models-chunk-Chunk-content_hash}

```python
content_hash: str = Field(min_length=64, max_length=64, pattern='^[0-9a-f]{64}$')
```

## `content_kind` \{#agrag-common-data_models-chunk-Chunk-content_kind}

```python
content_kind: Literal['text', 'table'] = 'text'
```

## `contextual_text` \{#agrag-common-data_models-chunk-Chunk-contextual_text}

```python
contextual_text: str
```

The text with its heading path above it, for embedding and reranking.

A chunk whose body already carries the headings returns its text unchanged.
Heading context is added only when headings live in metadata, as with a
table or a heading too long to fit in the body. When only outer headings
are missing, they go above the text. When a heading is missing below an
inline one, the whole path goes above the text to keep its order. Offsets
do not change.

## `created_at` \{#agrag-common-data_models-chunk-Chunk-created_at}

```python
created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
```

## `document_node_id` \{#agrag-common-data_models-chunk-Chunk-document_node_id}

```python
document_node_id: UUID
```

## `embedding` \{#agrag-common-data_models-chunk-Chunk-embedding}

```python
embedding: list[float] | None = None
```

## `extraction_fingerprint` \{#agrag-common-data_models-chunk-Chunk-extraction_fingerprint}

```python
extraction_fingerprint: str | None = None
```

## `from_node` \{#agrag-common-data_models-chunk-Chunk-from_node}

```python
from_node(properties:Mapping[str, Any]) -> Chunk
```

Build a Chunk from the flat properties of a stored Chunk node.

**Parameters:**

- **properties** (<code>Mapping\[str, Any\]</code>) – The stored node properties, including `id` as the node
  id string. `to_node_record().properties` omits `id`, which
  lives on the record, so merge it in first. `provenance` may be
  the JSON text that `to_node_record` writes or the decoded
  mapping.

**Returns:**

- <code>Chunk</code> – The validated Chunk.

**Raises:**

- <code>ValueError</code> – A property is missing, is not JSON when it should be, or
  does not validate. Pydantic's ValidationError is a ValueError.

## `heading_path` \{#agrag-common-data_models-chunk-Chunk-heading_path}

```python
heading_path: list[str] = Field(default_factory=list)
```

## `id` \{#agrag-common-data_models-chunk-Chunk-id}

```python
id: UUID
```

## `index` \{#agrag-common-data_models-chunk-Chunk-index}

```python
index: int = 0
```

## `llm_work` \{#agrag-common-data_models-chunk-Chunk-llm_work}

```python
llm_work: ChunkLlmWork | None = None
```

## `metadata` \{#agrag-common-data_models-chunk-Chunk-metadata}

```python
metadata: dict[str, Any] = Field(default_factory=dict)
```

## `provenance` \{#agrag-common-data_models-chunk-Chunk-provenance}

```python
provenance: TextProvenance | PageProvenance = Field(discriminator='kind')
```

## `schema_fingerprint` \{#agrag-common-data_models-chunk-Chunk-schema_fingerprint}

```python
schema_fingerprint: str | None = None
```

## `section_ids` \{#agrag-common-data_models-chunk-Chunk-section_ids}

```python
section_ids: list[UUID] = Field(default_factory=list)
```

## `section_label` \{#agrag-common-data_models-chunk-Chunk-section_label}

```python
section_label() -> str | None
```

Return the heading path as one line, or `None` when the path is empty.

Whitespace runs in a heading become one space, and runs of three or more
dashes become one dash, so a heading cannot end the text block of the
extraction prompt.

## `text` \{#agrag-common-data_models-chunk-Chunk-text}

```python
text: str
```

## `to_node_record` \{#agrag-common-data_models-chunk-Chunk-to_node_record}

```python
to_node_record() -> NodeRecord
```

Return this chunk as a GraphStore write record.

Provenance is flattened to a plain JSON-safe dict via model_dump.
GraphStore's own serialize.node_params only converts UUIDs and walks
containers.

**Raises:**

- <code>ValueError</code> – id is None.
