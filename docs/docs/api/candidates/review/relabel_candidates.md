---
title: agrag.candidates.review.relabel_candidates
sidebar_label: relabel_candidates
---

# `agrag.candidates.review.relabel_candidates` \{#agrag-candidates-review-relabel_candidates}

```python
relabel_candidates(graph_store:GraphStore, *, kind:Literal['entity', 'relation'], from_label:str, to_label:str) -> ReviewOutcome
```

Rename pending candidate groups and matching unresolved entity endpoints.

Pending groups whose new key has already been reviewed remain unchanged.
Groups at a pending destination merge by sharing the recomputed key.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Store containing the candidate groups.
- **kind** (<code>Literal['entity', 'relation']</code>) – Candidate kind to rename.
- **from_label** (<code>str</code>) – Current candidate label.
- **to_label** (<code>str</code>) – Replacement label.

**Returns:**

- <code>[ReviewOutcome](../../common/data_models/candidate_review/ReviewOutcome.md)</code> – Source keys moved and source keys skipped with their reasons.

**Raises:**

- <code>ValueError</code> – If `to_label` is malformed or reserved, or both labels
  are equal.
