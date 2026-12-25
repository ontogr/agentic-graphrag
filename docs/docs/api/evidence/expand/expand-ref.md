---
title: agrag.evidence.expand.expand
sidebar_label: expand
---

# `agrag.evidence.expand.expand` \{#agrag-evidence-expand-expand}

```python
expand(store:GraphStore, record:RecordKey | RecordRef, *, scope:frozenset[str], connections:Collection[ConnectionKind] | None = None, direction:Direction = Direction.BOTH, timeout:float | None = None) -> Expansion
```

Return the immediate connections of one record, one complete list a kind.

An entity has `assertion`, `participant`, `holder`, `mention` and
`member`. A relation has `endpoint` and `support`. A claim has
`participant`, `holder` and `claim`, which is its passage. A passage has
`mention`, `support`, `claim`, `document`, `previous` and `next`.

Every record of a result can be passed back as `record`, except a document. A
record that may not be shown is left out without a sign, and asking for it
gives the reply of a missing one.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **record** (<code>[RecordKey](../../common/data_models/expansion/RecordKey.md) | [RecordRef](../../common/data_models/expansion/RecordRef.md)</code>) – The record to start from.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **connections** (<code>Collection\[[ConnectionKind](../../common/data_models/expansion/ConnectionKind.md)\] | None</code>) – The kinds to read. None reads every kind the record has.
- **direction** (<code>[Direction](../../common/data_models/expansion/Direction.md)</code>) – Which asserted relations of an entity to return. A symmetric
  relation is returned for every direction. It changes no other kind.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>[Expansion](../../common/data_models/expansion/Expansion-ref.md)</code> – The record and its connections. A kind that fails does not stop the others.

**Raises:**

- <code>ValueError</code> – The record cannot be expanded, or does not have a requested kind.
