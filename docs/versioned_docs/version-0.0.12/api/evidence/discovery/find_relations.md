---
title: agrag.evidence.discovery.find_relations
sidebar_label: find_relations
---

# `agrag.evidence.discovery.find_relations` \{#agrag-evidence-discovery-find_relations}

```python
find_relations(store:GraphStore, *, scope:frozenset[str], source_id:str | None = None, target_id:str | None = None, source_type:str | None = None, target_type:str | None = None, relation_types:Sequence[str] = (), relation_ids:Sequence[str] = (), limit:int | None = None, cursor:str | None = None, timeout:float | None = None) -> RelationLookup
```

Return the stated relations that fit the given parts. Nothing is ranked.

Any part may be left out, so either end may be unknown. An entity id stands for
its whole matched group, and a type also covers its declared subtypes. A
symmetric relation fits in both directions. When the graph stores it once each way
with the same fields, it is returned once, and both ids find it.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **source_id** (<code>str | None</code>) – An entity id at the start of the relation.
- **target_id** (<code>str | None</code>) – An entity id at the end of the relation.
- **source_type** (<code>str | None</code>) – The entity type at the start.
- **target_type** (<code>str | None</code>) – The entity type at the end.
- **relation_types** (<code>Sequence\[str\]</code>) – The relation types to keep. Empty keeps every type.
- **relation_ids** (<code>Sequence\[str\]</code>) – The relation ids to keep. Empty keeps every relation.
- **limit** (<code>int | None</code>) – The most relations to return. None returns all of them.
- **cursor** (<code>str | None</code>) – The `next_cursor` of an earlier result for the same parts and
  scope, with any limit.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>[RelationLookup](../../common/data_models/discovery/RelationLookup.md)</code> – The relations, ordered by id.

**Raises:**

- <code>ValueError</code> – No part was given, or the limit is not positive.
- <code>[UnknownSchemaNameError](../../schema/errors/UnknownSchemaNameError.md)</code> – A type is not declared in the stored schema.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is malformed, belongs to another lookup, or
  names relations that changed.
