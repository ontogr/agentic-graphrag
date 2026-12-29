---
title: agrag.evidence.links.list_connections
sidebar_label: list_connections
---

# `agrag.evidence.links.list_connections` \{#agrag-evidence-links-list_connections}

```python
list_connections(view:EvidenceView, handles:Sequence[str] = (), *, view_id:str, scope:frozenset[str], kinds:Collection[HandleKind] | None = None, relation_type:str | None = None, limit:int | None = None, max_bytes:int | None = None, cursor:str | None = None) -> RecordReply
```

Return one row for each record that the graph links to each given record.

An entity links to relationships, claims and passages. A relationship or a claim
links to entities, passages and the exact sources in them. A passage links to
entities, relationships, claims and its document. A span gives the links of its
passage. A document links to its passages in reading order.

The answer has one group for each handle, in the order of `handles`. A group
starts with a line that names the record and counts its links, and that line is an
item of its own. Rows come in a fixed order, by kind and then by id or in reading
order. The order does not depend on `limit` or `max_bytes`. The links say what
is stored. They do not show that the documents say nothing else.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gave the handles.
- **handles** (<code>Sequence\[str\]</code>) – The records to start from. One that cannot be used gives its reason
  and does not stop the others.
- **view_id** (<code>str</code>) – The view id that came with the handles or the cursor.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read now.
- **kinds** (<code>Collection\[[HandleKind](../../common/data_models/record_view/HandleKind.md)\] | None</code>) – The kinds of linked record to list. None lists every kind.
- **relation_type** (<code>str | None</code>) – Lists only the relationships of this type.
- **limit** (<code>int | None</code>) – The most items of the reply. None sets no limit.
- **max_bytes** (<code>int | None</code>) – The most bytes of `text`, as JSON sends it. None sets no limit.
- **cursor** (<code>str | None</code>) – The `next_cursor` of an earlier reply. It stands for the handles, the
  kinds and the type, so give none of them with it. The limits can change.

**Returns:**

- <code>[RecordReply](../../common/data_models/record_view/RecordReply.md)</code> – The rows, or the part of them that fits.

**Raises:**

- <code>ValueError</code> – Not exactly one of `handles` and `cursor` was given, a type is
  given with other kinds than relationships, or a limit is too small.
- <code>UnknownSchemaNameError</code> – The schema has no such relation type.
- <code>[ViewChangedError](../view/ViewChangedError.md)</code> – The view is another one, or what it shows changed.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is not of this view and operation, or the rows
  changed.
