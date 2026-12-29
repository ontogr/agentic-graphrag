---
title: agrag.evidence.view.check_view
sidebar_label: check_view
---

# `agrag.evidence.view.check_view` \{#agrag-evidence-view-check_view}

```python
check_view(view:EvidenceView, *, view_id:str, scope:frozenset[str]) -> None
```

Check that a view is the one a caller means and still shows the present state.

Call it after the reads of an operation and before their result is used. A change
during the reads is then found as well.

**Parameters:**

- **view** (<code>[EvidenceView](EvidenceView.md)</code>) – The view.
- **view_id** (<code>str</code>) – The view id that came with the handles or the cursor.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read now.

**Raises:**

- <code>[ViewChangedError](ViewChangedError.md)</code> – The view id, the scope, or a document, match or schema that
  the caller can see is not the one of the view.
