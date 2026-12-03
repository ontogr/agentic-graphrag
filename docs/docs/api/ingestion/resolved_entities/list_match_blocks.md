---
title: agrag.ingestion.resolved_entities.list_match_blocks
sidebar_label: list_match_blocks
---

# `agrag.ingestion.resolved_entities.list_match_blocks` \{#agrag-ingestion-resolved_entities-list_match_blocks}

```python
list_match_blocks(graph_store:GraphStore, *, limit:int = PAGE_SIZE_DEFAULT, after_key:tuple[str, str] | None = None) -> list[MatchBlock]
```

Return committed keep apart blocks in creation-time order.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph holding the blocks.
- **limit** (<code>int</code>) – Maximum rows, between 1 and 500. Defaults to 100.
- **after_key** (<code>tuple\[str, str\] | None</code>) – Keyset cursor `(created_at, id)` from the last row of a
  previous page, or None for the first page.

**Returns:**

- <code>list\[[MatchBlock](../../common/data_models/resolved_entity/MatchBlock.md)\]</code> – The keep apart blocks, in ascending creation-time and id order.
