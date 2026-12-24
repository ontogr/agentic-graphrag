---
title: agrag.evidence.entities.visible_groups
sidebar_label: visible_groups
---

# `agrag.evidence.entities.visible_groups` \{#agrag-evidence-entities-visible_groups}

```python
visible_groups(store:GraphStore, entity_ids:Sequence[str], resolved:ResolvedScope, support_limit:int, *, schema:GraphSchema, allowed:frozenset[str] | None = None, bodies:bool = True, current_only:bool = False, timeout:float | None = None) -> dict[str, VisibleGroup]
```

Return the matched group of each id, with the members that are in scope.

A member joins the group only when a passage in scope mentions it, so a
member outside the scope adds no name, passage or edge. The group is shown
by its member with the most passages in scope. An id with no member in
scope is left out of the result. So is the id of a member that may not be
shown, because its group would reveal what it was joined with.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **entity_ids** (<code>Sequence\[str\]</code>) – Entity ids or resolved entity ids.
- **resolved** (<code>ResolvedScope</code>) – The document scope the passages must belong to.
- **support_limit** (<code>int</code>) – The most passages listed for the group.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema the entities belong to.
- **allowed** (<code>frozenset\[str\] | None</code>) – The labels that may show, or None for every declared type.
- **bodies** (<code>bool</code>) – Whether to load the text of the passages. No result holds it.
- **current_only** (<code>bool</code>) – Whether a passage counts only when it has the current
  content of its document. See `entity_mentions_query`.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>dict\[str, [VisibleGroup](VisibleGroup.md)\]</code> – The group by requested id.
