---
title: agrag.evidence.delivered.keep_delivered_text
sidebar_label: keep_delivered_text
---

# `agrag.evidence.delivered.keep_delivered_text` \{#agrag-evidence-delivered-keep_delivered_text}

```python
keep_delivered_text(store:GraphStore, items:Sequence[ReplyItem], *, scope:frozenset[str], timeout:float, fetches:dict[str, FetchOutcome], consulted:dict[tuple[str, int | None], FetchOutcome]) -> bool
```

Read the original text that an open call delivered and keep its outcomes.

Every delivered piece counts as consulted, so a decision that read it is
reviewed when the text changes. Only text delivered to its end is kept as
fetched, which is what lets a decision cite it. The text is read again by its
evidence id, so the caller holds the same record that a fetch of it would give.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **items** (<code>Sequence\[[ReplyItem](../../common/data_models/record_view/ReplyItem.md)\]</code>) – The items of the reply. Each names the text it delivered and, once
  that text reached its end, the evidence id that can be cited.
- **scope** (<code>frozenset\[str\]</code>) – Document keys that the caller may read.
- **timeout** (<code>float</code>) – The timeout of the read.
- **fetches** (<code>dict\[str, [FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]</code>) – The fetched outcomes of the caller, by evidence id. Complete outcomes
  are added to it.
- **consulted** (<code>dict\[tuple\[str, int | None\], [FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]</code>) – The text-bearing outcomes of the caller, by evidence id and
  activation sequence. Every outcome with text is added to it.

**Returns:**

- <code>bool</code> – Whether a part of the text could not be read. A failed read keeps nothing.
