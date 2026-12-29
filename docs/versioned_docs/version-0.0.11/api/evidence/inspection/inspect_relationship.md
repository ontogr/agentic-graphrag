---
title: agrag.evidence.inspection.inspect_relationship
sidebar_label: inspect_relationship
---

# `agrag.evidence.inspection.inspect_relationship` \{#agrag-evidence-inspection-inspect_relationship}

```python
inspect_relationship(store:GraphStore, relation_id:str, *, scope:frozenset[str], categories:Collection[RelationshipCategory] = tuple(RelationshipCategory), limit:int | None = None, cursor:str | None = None, timeout:float | None = None) -> RelationshipInspection
```

Return one stated relation, and the requested categories about it.

The relation always comes with its direction, its meaning in the schema and
every current passage that states it, with quotes. The passages are read in any
case, because a relation without one is not visible.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **relation_id** (<code>str</code>) – The id of the relation, as a canonical UUID string.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **categories** (<code>Collection\[[RelationshipCategory](../../common/data_models/inspection/RelationshipCategory.md)\]</code>) – What to read besides the relation.
- **limit** (<code>int | None</code>) – The most records of each category. None returns all of them.
- **cursor** (<code>str | None</code>) – The `next_cursor` of one category in an earlier result for the same
  id and scope. Only that category is read on, with any limit.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>[RelationshipInspection](../../common/data_models/inspection/RelationshipInspection.md)</code> – The relation with one inventory for each requested category.

**Raises:**

- <code>ValueError</code> – A category is unknown, or the limit is not positive.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is malformed, belongs to another request, or
  names a category whose records changed.
