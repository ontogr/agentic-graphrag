---
title: agrag.evidence.claims.read_claim_sentences
sidebar_label: read_claim_sentences
---

# `agrag.evidence.claims.read_claim_sentences` \{#agrag-evidence-claims-read_claim_sentences}

```python
read_claim_sentences(store:GraphStore, claim_id:str, resolved:ResolvedScope, *, timeout:float | None = None) -> tuple[ClaimRecord, list[str]] | None
```

Return one visible claim with the text of each of its sources, in order.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **claim_id** (<code>str</code>) – The id of the claim.
- **resolved** (<code>ResolvedScope</code>) – The document scope the owning passage must belong to.
- **timeout** (<code>float | None</code>) – Timeout in seconds for the store read.

**Returns:**

- <code>tuple\[[ClaimRecord](../../common/data_models/claim/ClaimRecord.md), list\[str\]\] | None</code> – The claim and one text for each entry of its `sources`, or None when the
- <code>tuple\[[ClaimRecord](../../common/data_models/claim/ClaimRecord.md), list\[str\]\] | None</code> – claim is missing or not visible in scope.
