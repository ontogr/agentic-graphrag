---
title: agrag.evidence.cursors
sidebar_label: cursors
---

# `agrag.evidence.cursors` \{#agrag-evidence-cursors}

Continue a passage search from where an earlier page of it ended.

A cursor names a search, a place in its ranking and the content of that ranking.
The next page runs the search again and is returned only when the ranking is the
same, so pages of any size never repeat or skip a passage.

**Classes:**

- [**SearchCursorError**](SearchCursorError.md) – A cursor that cannot continue the search it was passed to.

**Functions:**

- [**digest**](digest.md) – Return a short digest of a JSON value, for comparison only.
- [**read_cursor**](read_cursor.md) – Return the offset and the ranking digest that a cursor names.
- [**write_cursor**](write_cursor.md) – Return the cursor for a place in the ranking of one search.
