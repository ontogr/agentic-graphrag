---
title: agrag.graphdb.entity_groups.read_entity_groups
sidebar_label: read_entity_groups
---

# `agrag.graphdb.entity_groups.read_entity_groups` \{#agrag-graphdb-entity_groups-read_entity_groups}

```python
read_entity_groups(graph_store:GraphStore | GraphStoreTransaction, entity_ids:Sequence[UUID]) -> dict[UUID, EntityGroup]
```

Return the group of each entity, ranked by every passage of its members.

**Parameters:**

- **graph_store** (<code>[GraphStore](../base/GraphStore.md) | [GraphStoreTransaction](../base/GraphStoreTransaction.md)</code>) – Where the entities live.
- **entity_ids** (<code>Sequence\[UUID\]</code>) – Entity ids or resolved entity ids.

**Returns:**

- <code>dict\[UUID, [EntityGroup](../../common/data_models/entity_group/EntityGroup.md)\]</code> – The group by requested id. An id with no committed entity is absent.
