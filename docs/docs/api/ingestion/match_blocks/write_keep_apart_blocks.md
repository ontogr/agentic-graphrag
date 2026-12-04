---
title: agrag.ingestion.match_blocks.write_keep_apart_blocks
sidebar_label: write_keep_apart_blocks
---

# `agrag.ingestion.match_blocks.write_keep_apart_blocks` \{#agrag-ingestion-match_blocks-write_keep_apart_blocks}

```python
write_keep_apart_blocks(txn:GraphStoreTransaction, pairs:Sequence[tuple[UUID, UUID]], *, block_source:BlockSource, pending_job_id:str | None, reason:str | None = None) -> None
```

Upsert keep apart blocks for each pair in an open transaction.

A user block replaces a model block, while a model block leaves an
existing user block unchanged. Blocks written by a job carry its id so
commit publishes them and rollback removes them.

**Parameters:**

- **txn** (<code>[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)</code>) – The transaction to write in.
- **pairs** (<code>Sequence\[tuple\[UUID, UUID\]\]</code>) – Entity id pairs to keep apart.
- **block_source** (<code>[BlockSource](../../common/data_models/resolved_entity/BlockSource.md)</code>) – Whether the block comes from a user or the model.
- **pending_job_id** (<code>str | None</code>) – The in-flight job's id, or None outside a job.
- **reason** (<code>str | None</code>) – Optional explanation to store with the block.
