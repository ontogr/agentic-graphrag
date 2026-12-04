---
title: agrag.ingestion.match_blocks.write_model_blocks
sidebar_label: write_model_blocks
---

# `agrag.ingestion.match_blocks.write_model_blocks` \{#agrag-ingestion-match_blocks-write_model_blocks}

```python
write_model_blocks(graph_store:GraphStore, pairs:Sequence[tuple[UUID, UUID]], *, pending_job_id:str | None = None) -> None
```

Write standalone model rejections under the match-write lock.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph holding the entities.
- **pairs** (<code>Sequence\[tuple\[UUID, UUID\]\]</code>) – Entity id pairs the model refused to match.
- **pending_job_id** (<code>str | None</code>) – The in-flight job's id, or None for a committed block.
