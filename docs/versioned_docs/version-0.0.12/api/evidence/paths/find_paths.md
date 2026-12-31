---
title: agrag.evidence.paths.find_paths
sidebar_label: find_paths
---

# `agrag.evidence.paths.find_paths` \{#agrag-evidence-paths-find_paths}

```python
find_paths(view:EvidenceView, start:str | None = None, end:str | None = None, *, view_id:str, scope:frozenset[str], seconds:float | None = None, max_bytes:int | None = None, cursor:str | None = None) -> RecordReply
```

Return the shortest chains of stated relations between two entities.

A chain is a row of entities. Each of its steps lists every relation between its
two entities, with the arrow as stored and the places that state it. Every chain
has the same number of steps, and no shorter one exists in what the caller may
see. The order of the chains is fixed and says nothing about their worth. No limit
on the number of steps is applied.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gave the handles.
- **start** (<code>str | None</code>) – The handle of one entity.
- **end** (<code>str | None</code>) – The handle of the other entity.
- **view_id** (<code>str</code>) – The view id that came with the handles or the cursor.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read now.
- **seconds** (<code>float | None</code>) – Stop after the read during which this time runs out. The reply then
  says that the search is not finished, and its cursor goes on. None sets no
  limit.
- **max_bytes** (<code>int | None</code>) – The most bytes of `text`, as JSON sends it. None sets no limit.
- **cursor** (<code>str | None</code>) – The `next_cursor` of an earlier reply. It stands for both handles, so
  give neither with it.

**Returns:**

- <code>[RecordReply](../../common/data_models/record_view/RecordReply.md)</code> – The chains, or the part of them that fits. `total` is their number once the
- <code>[RecordReply](../../common/data_models/record_view/RecordReply.md)</code> – search is finished.

**Raises:**

- <code>ValueError</code> – Not exactly two handles or one cursor were given, a handle does not
  name an entity that is open here, or `max_bytes` is too small.
- <code>[ViewChangedError](../view/ViewChangedError.md)</code> – The view is another one, what it shows changed, or a
  relationship in scope changed since the search began.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is not of this view and operation.
