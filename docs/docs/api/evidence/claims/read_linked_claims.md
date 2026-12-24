---
title: agrag.evidence.claims.read_linked_claims
sidebar_label: read_linked_claims
---

# `agrag.evidence.claims.read_linked_claims` \{#agrag-evidence-claims-read_linked_claims}

```python
read_linked_claims(store:GraphStore, entity_ids:Sequence[str], resolved:ResolvedScope, *, role:Literal['about', 'holder'] = 'about', timeout:float | None = None) -> list[ClaimRecord]
```

Return every visible claim that links one of the entities, ordered by id.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **entity_ids** (<code>Sequence\[str\]</code>) – The stored entity ids. Pass every member of a matched group.
- **resolved** (<code>ResolvedScope</code>) – The document scope the owning passages must belong to.
- **role** (<code>Literal['about', 'holder']</code>) – `about` for the claims about the entities, `holder` for the claims
  that the entities hold.
- **timeout** (<code>float | None</code>) – Timeout in seconds for the store read.

**Returns:**

- <code>list\[[ClaimRecord](../../common/data_models/claim/ClaimRecord.md)\]</code> – The claims. None are left out.
