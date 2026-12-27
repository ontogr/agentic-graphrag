---
title: agrag.evidence.navigate.read_neighbor_passage
sidebar_label: read_neighbor_passage
---

# `agrag.evidence.navigate.read_neighbor_passage` \{#agrag-evidence-navigate-read_neighbor_passage}

```python
read_neighbor_passage(store:GraphStore, evidence_id:str, relation:NavigationRelation, *, scope:frozenset[str], timeout:float | None = None) -> NavigationResult
```

Return the passage before or after one evidence id in reading order.

A span id starts from the chunk of its version that covers the first
character of the span. A chunk id starts from that chunk. Neighbors are read
in the version of the starting chunk, whether or not that version is current.
An id that names no evidence in scope, and a missing id, both give
`unavailable`.

The item holds the whole passage.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **evidence_id** (<code>str</code>) – The evidence id of the starting passage.
- **relation** (<code>[NavigationRelation](../../common/data_models/navigation/NavigationRelation.md)</code>) – `previous` or `next`.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents the caller may read. An empty scope makes
  every id unavailable.
- **timeout** (<code>float | None</code>) – Server-side transaction timeout in seconds for each store read.
  None uses the server's default.

**Returns:**

- <code>[NavigationResult](../../common/data_models/navigation/NavigationResult.md)</code> – The neighbor, the status and the version of the starting passage.
