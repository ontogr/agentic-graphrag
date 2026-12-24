---
title: agrag.evidence.claims.read_visible_claims
sidebar_label: read_visible_claims
---

# `agrag.evidence.claims.read_visible_claims` \{#agrag-evidence-claims-read_visible_claims}

```python
read_visible_claims(store:GraphStore, resolved:ResolvedScope, *, timeout:float | None = None) -> list[tuple[ClaimRecord, list[float] | None]]
```

Return every visible claim in scope with its stored vector, ordered by id.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **resolved** (<code>ResolvedScope</code>) – The document scope the owning passages must belong to.
- **timeout** (<code>float | None</code>) – Timeout in seconds for the store read.

**Returns:**

- <code>list\[tuple\[[ClaimRecord](../../common/data_models/claim/ClaimRecord.md), list\[float\] | None\]\]</code> – Each claim and its vector, or None when the graph stores none for it.
