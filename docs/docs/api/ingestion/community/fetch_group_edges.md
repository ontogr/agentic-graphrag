---
title: agrag.ingestion.community.fetch_group_edges
sidebar_label: fetch_group_edges
---

# `agrag.ingestion.community.fetch_group_edges` \{#agrag-ingestion-community-fetch_group_edges}

```python
fetch_group_edges(graph_store:GraphStore | GraphStoreTransaction, *, schema:GraphSchema, page_size:int = 5000) -> tuple[list[WeightedEdge], dict[str, set[str]]]
```

Return current-schema relations collapsed onto their entity groups.

Each raw end is replaced by the shown id of the group its entity belongs
to. A relation whose two ends land in one group is dropped. Raw relations
landing on the same ordered pair of groups with the same type become one
edge, weighted by the number of distinct chunk ids supporting any of them,
so a passage counts once.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md) | [GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)</code>) – Where the relations and groups are read from.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The active entity and relation types for this graph.
- **page_size** (<code>int</code>) – Rows fetched per page of relations.

**Returns:**

- <code>list\[[WeightedEdge](WeightedEdge.md)\]</code> – The weighted edges between group shown ids, and each group's raw
- <code>dict\[str, set\[str\]\]</code> – member ids keyed by its shown id.
