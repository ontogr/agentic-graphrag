---
title: agrag.evidence.cursors.read_cursor
sidebar_label: read_cursor
---

# `agrag.evidence.cursors.read_cursor` \{#agrag-evidence-cursors-read_cursor}

```python
read_cursor(cursor:str | None, request:str) -> tuple[int, str | None]
```

Return the offset and the ranking digest that a cursor names.

**Parameters:**

- **cursor** (<code>str | None</code>) – The cursor, or None for the first page.
- **request** (<code>str</code>) – The digest of the search it must belong to.

**Returns:**

- <code>tuple\[int, str | None\]</code> – The place, and None as the ranking digest without a cursor.

**Raises:**

- <code>[SearchCursorError](SearchCursorError.md)</code> – The cursor is malformed or names another search.
