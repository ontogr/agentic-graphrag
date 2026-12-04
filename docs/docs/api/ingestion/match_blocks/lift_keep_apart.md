---
title: agrag.ingestion.match_blocks.lift_keep_apart
sidebar_label: lift_keep_apart
---

# `agrag.ingestion.match_blocks.lift_keep_apart` \{#agrag-ingestion-match_blocks-lift_keep_apart}

```python
lift_keep_apart(graph_store:GraphStore, entity_a_id:UUID, entity_b_id:UUID) -> bool
```

Delete the block on a pair so a later call may match it again.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph that holds the block.
- **entity_a_id** (<code>UUID</code>) – One endpoint of the pair.
- **entity_b_id** (<code>UUID</code>) – The other endpoint.

**Returns:**

- <code>bool</code> – Whether a block was removed.
