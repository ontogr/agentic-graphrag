---
title: agrag.evidence.cursors.take_page
sidebar_label: take_page
---

# `agrag.evidence.cursors.take_page` \{#agrag-evidence-cursors-take_page}

```python
take_page(records:Sequence[_RecordT], *, request:str, limit:int | None, cursor:str | None = None, content:Callable[[_RecordT], str] = BaseModel.model_dump_json) -> Page[_RecordT]
```

Return one page of a complete list in a fixed order.

**Parameters:**

- **records** (<code>Sequence\[\_RecordT\]</code>) – The whole list.
- **request** (<code>str</code>) – The digest of everything that decides the list.
- **limit** (<code>int | None</code>) – The most records of the page. None gives the rest of the list.
- **cursor** (<code>str | None</code>) – The `next_cursor` of an earlier page of the same request.
- **content** (<code>Callable\\[[\_RecordT\], str\]</code>) – Returns the text that shows whether a record changed.

**Returns:**

- <code>[Page](Page.md)\[\_RecordT\]</code> – The page.

**Raises:**

- <code>[SearchCursorError](SearchCursorError.md)</code> – The cursor is malformed, belongs to another request, or
  names a list whose records changed.
