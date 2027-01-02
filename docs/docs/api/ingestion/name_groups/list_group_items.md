---
title: agrag.ingestion.name_groups.list_group_items
sidebar_label: list_group_items
---

# `agrag.ingestion.name_groups.list_group_items` \{#agrag-ingestion-name_groups-list_group_items}

```python
list_group_items(graph_store:GraphStore, *, limit:int, max_chars:int, schema:GraphSchema, skip:Collection[str] = frozenset()) -> tuple[list[PendingItem], int]
```

List questions for a client: equal names first, then similar names.

A question that shares an entity with an earlier question of the page waits for
a later page, so an answer never changes what another card shows.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where the mentions live.
- **limit** (<code>int</code>) – The most questions to return.
- **max_chars** (<code>int</code>) – The most characters of input. The first question is always
  returned.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Names the type each question is shown with.
- **skip** (<code>Collection\[str\]</code>) – Ids of questions that are not listed. Similar names wait while a
  name is open, skipped or not.

**Returns:**

- <code>list\[[PendingItem](../../common/data_models/client_enrichment/PendingItem.md)\]</code> – The items, and how many questions are open in all. Questions about similar
- <code>int</code> – names are not counted while a name is open.
