---
title: agrag.evidence.record_text.record_rows
sidebar_label: record_rows
---

# `agrag.evidence.record_text.record_rows` \{#agrag-evidence-record_text-record_rows}

```python
record_rows(view:EvidenceView, records:Sequence[Record], *, query:str = '') -> list[str]
```

Return one row for each record, and give each of them a handle.

The records must come from reads in the scope of the view. Call `check_view`
between those reads and this function.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gives the handles.
- **records** (<code>Sequence\[[Record](Record.md)\]</code>) – The records to write. A fetched passage must have text.
- **query** (<code>str</code>) – The question. The row of a passage then shows the sentence that shares
  the most words with it, instead of the first one.

**Returns:**

- <code>list\[str\]</code> – The rows, in the order of the records.
