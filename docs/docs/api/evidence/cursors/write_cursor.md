---
title: agrag.evidence.cursors.write_cursor
sidebar_label: write_cursor
---

# `agrag.evidence.cursors.write_cursor` \{#agrag-evidence-cursors-write_cursor}

```python
write_cursor(offset:int, request:str, content:str) -> str
```

Return the cursor for a place in the ranking of one search.

**Parameters:**

- **offset** (<code>int</code>) – The number of passages before the next page.
- **request** (<code>str</code>) – The digest of the search.
- **content** (<code>str</code>) – The digest of the whole ranking.

**Returns:**

- <code>str</code> – The cursor.
