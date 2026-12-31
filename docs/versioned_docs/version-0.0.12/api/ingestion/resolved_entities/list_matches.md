---
title: agrag.ingestion.resolved_entities.list_matches
sidebar_label: list_matches
---

# `agrag.ingestion.resolved_entities.list_matches` \{#agrag-ingestion-resolved_entities-list_matches}

```python
list_matches(graph_store:GraphStore, *, entity_id:UUID | None = None, limit:int = PAGE_SIZE_DEFAULT, after_key:tuple[str, str] | None = None) -> list[MatchRecord]
```

Return committed match records in decided-time order.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph holding the match edges.
- **entity_id** (<code>UUID | None</code>) – When set, only matches touching this entity are returned.
- **limit** (<code>int</code>) – Maximum rows, between 1 and 500. Defaults to 100.
- **after_key** (<code>tuple\[str, str\] | None</code>) – Keyset cursor `(decided_at, id)` from the last row of a
  previous page, or None for the first page.

**Returns:**

- <code>list\[[MatchRecord](../../common/data_models/resolved_entity/MatchRecord.md)\]</code> – The match records, in ascending decided-time and id order.
