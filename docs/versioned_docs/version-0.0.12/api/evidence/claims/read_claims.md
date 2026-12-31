---
title: agrag.evidence.claims.read_claims
sidebar_label: read_claims
---

# `agrag.evidence.claims.read_claims` \{#agrag-evidence-claims-read_claims}

```python
read_claims(store:GraphStore, choice:ClaimChoice, ids:Collection[str], resolved:ResolvedScope, *, shown:Callable[[Collection[str]], Awaitable[Mapping[str, VisibleGroup]]], timeout:float | None = None) -> list[ClaimRecord]
```

Return the visible claims that some ids choose, without loading passage text.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **choice** (<code>[ClaimChoice](ClaimChoice.md)</code>) – What `ids` holds: claims, entities that the claims are about,
  entities that hold them, or the chunks that own them.
- **ids** (<code>Collection\[str\]</code>) – The ids to look up.
- **resolved** (<code>ResolvedScope</code>) – The document scope the owning passages must belong to.
- **shown** (<code>Callable\\[[Collection\[str\]\], Awaitable\[Mapping\[str, [VisibleGroup](../entities/VisibleGroup.md)\]\]\]</code>) – Returns the visible groups of some stored entity ids.
- **timeout** (<code>float | None</code>) – Timeout in seconds for the store read.

**Returns:**

- <code>list\[[ClaimRecord](../../common/data_models/claim/ClaimRecord.md)\]</code> – The claims, ordered by id. None are left out.
