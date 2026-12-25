---
title: agrag.evidence.view.open_view
sidebar_label: open_view
---

# `agrag.evidence.view.open_view` \{#agrag-evidence-view-open_view}

```python
open_view(store:GraphStore, *, scope:frozenset[str], after:EvidenceView | None = None, tag:str = '', timeout:float | None = None) -> EvidenceView
```

Open a view of the graph for one caller.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read.
- **after** (<code>[EvidenceView](EvidenceView.md) | None</code>) – The view that this one replaces for the same caller. Its handles are
  never given to other records, and are reported as stale. Its tag is
  kept.
- **tag** (<code>str</code>) – Up to eight lowercase letters at the end of every handle. Callers
  whose views do not follow each other, such as the sessions of a server
  that restarts, use different tags so that an old handle is refused
  and never names another record.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read of the view.

**Returns:**

- <code>[EvidenceView](EvidenceView.md)</code> – The view. It has given out no handle yet.

**Raises:**

- <code>ValueError</code> – The tag has other characters than lowercase letters.
- <code>StoredSchemaMissingError</code> – The graph has no stored schema.
