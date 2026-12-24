---
title: agrag.evidence.inspection.inspect_claim
sidebar_label: inspect_claim
---

# `agrag.evidence.inspection.inspect_claim` \{#agrag-evidence-inspection-inspect_claim}

```python
inspect_claim(store:GraphStore, claim_id:str, *, scope:frozenset[str], categories:Collection[ClaimCategory] = tuple(ClaimCategory), limit:int | None = None, cursor:str | None = None, timeout:float | None = None) -> ClaimInspection
```

Return one claim, and the requested categories about it.

The claim always comes with the exact text of the sentences it cites and the id
of the passage that owns it. A holder is reported apart from the participants,
and what it says is not a fact about them.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **claim_id** (<code>str</code>) – The id of the claim, as a canonical UUID string.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **categories** (<code>Collection\[[ClaimCategory](../../common/data_models/inspection/ClaimCategory.md)\]</code>) – What to read besides the claim.
- **limit** (<code>int | None</code>) – The most records of each category. None returns all of them.
- **cursor** (<code>str | None</code>) – The `next_cursor` of one category in an earlier result for the same
  id and scope. Only that category is read on, with any limit.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>[ClaimInspection](../../common/data_models/inspection/ClaimInspection.md)</code> – The claim with one inventory for each requested category.

**Raises:**

- <code>ValueError</code> – A category is unknown, or the limit is not positive.
- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is malformed, belongs to another request, or
  names a category whose records changed.
