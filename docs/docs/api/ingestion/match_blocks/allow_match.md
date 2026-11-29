---
title: agrag.ingestion.match_blocks.allow_match
sidebar_label: allow_match
---

# `agrag.ingestion.match_blocks.allow_match` \{#agrag-ingestion-match_blocks-allow_match}

```python
allow_match(graph_store:GraphStore, entity_a_id:UUID, entity_b_id:UUID) -> bool
```

Delete the block on a pair so a later call may match it again.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph that holds the block.
- **entity_a_id** (<code>UUID</code>) – One endpoint of the pair.
- **entity_b_id** (<code>UUID</code>) – The other endpoint.

**Returns:**

- <code>bool</code> – Whether a block was removed.
