---
title: agrag.ingestion.match_blocks.write_model_blocks
sidebar_label: write_model_blocks
---

# `agrag.ingestion.match_blocks.write_model_blocks` \{#agrag-ingestion-match_blocks-write_model_blocks}

```python
write_model_blocks(graph_store:GraphStore, pairs:Sequence[tuple[UUID, UUID]]) -> None
```

Write standalone model rejections under the match-write lock.
