---
title: agrag.evidence.records.open_records
sidebar_label: open_records
---

# `agrag.evidence.records.open_records` \{#agrag-evidence-records-open_records}

```python
open_records(view:EvidenceView, handles:Sequence[str] = (), *, view_id:str, scope:frozenset[str], source_scope:SourceScope | None = None, max_bytes:int | None = None, cursor:str | None = None) -> RecordReply
```

Return the full stored record or the original text behind each handle.

Handles of all kinds can be mixed. One that cannot be opened gives its reason and
not stop the others. A record that is hidden from the caller gives the same
answer as one that does not exist.

An evidence id can stand in the place of a handle. It names original text of one
version of a document and outlives the view, and the reply gives it a handle.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gave the handles.
- **handles** (<code>Sequence\[str\]</code>) – The handles or evidence ids to open, in the order of the answer.
- **view_id** (<code>str</code>) – The view id that came with the handles or the cursor.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read now.
- **source_scope** (<code>[SourceScope](../../common/data_models/record_view/SourceScope.md) | None</code>) – How much original text to return for spans and passages. None
  gives the exact words of a span and the whole of a passage. Other records
  ignore it and say so.
- **max_bytes** (<code>int | None</code>) – The most bytes of `text`, as JSON sends it. None sets no limit.
- **cursor** (<code>str | None</code>) – The `next_cursor` of an earlier reply. It stands for the handles and
  the source scope, so give neither with it.

**Returns:**

- <code>[RecordReply](../../common/data_models/record_view/RecordReply.md)</code> – The records, or the part of them that fits.

**Raises:**

- <code>ValueError</code> – Not exactly one of `handles` and `cursor` was given, or the
  limit is too small to hold any text.
- <code>[ViewChangedError](../view/ViewChangedError.md)</code> – The view is another one, or what it shows changed.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is not of this view and operation, or the rest
  of the answer changed.
