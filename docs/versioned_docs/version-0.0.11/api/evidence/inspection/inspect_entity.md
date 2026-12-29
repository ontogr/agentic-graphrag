---
title: agrag.evidence.inspection.inspect_entity
sidebar_label: inspect_entity
---

# `agrag.evidence.inspection.inspect_entity` \{#agrag-evidence-inspection-inspect_entity}

```python
inspect_entity(store:GraphStore, entity_id:str, *, scope:frozenset[str], categories:Collection[EntityCategory] = tuple(EntityCategory), limit:int | None = None, cursor:str | None = None, timeout:float | None = None) -> EntityInspection
```

Return the identity of one entity, and the requested categories about it.

The id may be that of any member or of the resolved entity, and all give the
same result. Relations and claims of every member are included. A relation
whose two ends are members of the group is both outgoing and incoming.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **entity_id** (<code>str</code>) – The id of the entity, as a canonical UUID string.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **categories** (<code>Collection\[[EntityCategory](../../common/data_models/inspection/EntityCategory.md)\]</code>) – What to read. The other categories are not read.
- **limit** (<code>int | None</code>) – The most records of each category. None returns all of them.
- **cursor** (<code>str | None</code>) – The `next_cursor` of one category in an earlier result for the same
  id and scope. Only that category is read on, with any limit.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>[EntityInspection](../../common/data_models/inspection/EntityInspection.md)</code> – The entity with one inventory for each requested category.

**Raises:**

- <code>ValueError</code> – A category is unknown, or the limit is not positive.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is malformed, belongs to another request, or
  names a category whose records changed.
