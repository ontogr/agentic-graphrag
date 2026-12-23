---
title: agrag.evidence.cursors.cursor_request
sidebar_label: cursor_request
---

# `agrag.evidence.cursors.cursor_request` \{#agrag-evidence-cursors-cursor_request}

```python
cursor_request(cursor:str) -> str
```

Return the digest of the request that a list cursor belongs to.

**Raises:**

- <code>[SearchCursorError](SearchCursorError.md)</code> – The text is not the cursor of a list.
