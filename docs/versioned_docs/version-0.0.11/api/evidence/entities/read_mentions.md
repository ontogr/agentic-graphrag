---
title: agrag.evidence.entities.read_mentions
sidebar_label: read_mentions
---

# `agrag.evidence.entities.read_mentions` \{#agrag-evidence-entities-read_mentions}

```python
read_mentions(store:GraphStore, entity_ids:Sequence[str], resolved:ResolvedScope, *, bodies:bool = True, timeout:float | None = None) -> list[tuple[str, StoredChunk]]
```

Return every current passage in scope that mentions one of the entities.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **entity_ids** (<code>Sequence\[str\]</code>) – Stored entity ids.
- **resolved** (<code>ResolvedScope</code>) – The document scope the passages must belong to.
- **bodies** (<code>bool</code>) – Whether to load the text of the passages.
- **timeout** (<code>float | None</code>) – Timeout in seconds for the store read.

**Returns:**

- <code>list\[tuple\[str, StoredChunk\]\]</code> – One pair for each entity and passage, in document and reading order.
