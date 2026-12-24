---
title: agrag.evidence.expand.expand_many
sidebar_label: expand_many
---

# `agrag.evidence.expand.expand_many` \{#agrag-evidence-expand-expand_many}

```python
expand_many(store:GraphStore, records:Sequence[RecordKey | RecordRef], *, scope:frozenset[str], connections:Mapping[RecordKind, Collection[ConnectionKind]] | None = None, direction:Direction = Direction.BOTH, timeout:float | None = None) -> list[Expansion]
```

Return what `expand` returns for each record, with shared reads.

Each connection is read once for all the records of a kind, and each entity once
for the whole call. Nothing is kept after the call. A read that fails is reported
by every record that needed it.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **records** (<code>Sequence\[[RecordKey](../../common/data_models/expansion/RecordKey.md) | [RecordRef](../../common/data_models/expansion/RecordRef.md)\]</code>) – The records to start from, of any kinds. A repeated one is read once.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **connections** (<code>Mapping\[[RecordKind](../../common/data_models/expansion/RecordKind.md), Collection\[[ConnectionKind](../../common/data_models/expansion/ConnectionKind.md)\]\] | None</code>) – The connections to read for each kind of record. A kind of record
  that is not listed gives the record alone. None reads every connection.
- **direction** (<code>[Direction](../../common/data_models/expansion/Direction.md)</code>) – Which asserted relations of an entity to return.
- **timeout** (<code>float | None</code>) – Timeout in seconds for each store read.

**Returns:**

- <code>list\[[Expansion](../../common/data_models/expansion/Expansion-ref.md)\]</code> – One reply for each entry of `records`, in the same order.

**Raises:**

- <code>ValueError</code> – A record cannot be expanded, or does not have a requested kind.
