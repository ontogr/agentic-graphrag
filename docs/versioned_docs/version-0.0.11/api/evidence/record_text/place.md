---
title: agrag.evidence.record_text.place
sidebar_label: place
---

# `agrag.evidence.record_text.place` \{#agrag-evidence-record_text-place}

```python
place(view:EvidenceView, passage:EvidenceSearchHit | FetchOutcome | NavigationItem, location:EvidenceLocation | None = None) -> str
```

Return the document and headings of a passage, and where its text stands.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gives the handles.
- **passage** (<code>[EvidenceSearchHit](../../common/data_models/evidence/EvidenceSearchHit.md) | [FetchOutcome](../../common/data_models/evidence/FetchOutcome.md) | [NavigationItem](../../common/data_models/navigation/NavigationItem.md)</code>) – The passage.
- **location** (<code>[EvidenceLocation](../../common/data_models/evidence/EvidenceLocation.md) | None</code>) – The place of a part of it. None gives the whole passage.

**Returns:**

- <code>str</code> – The place in words.
