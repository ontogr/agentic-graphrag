---
title: agrag.ingestion.resolved_entities.fetch_active_component_members
sidebar_label: fetch_active_component_members
---

# `agrag.ingestion.resolved_entities.fetch_active_component_members` \{#agrag-ingestion-resolved_entities-fetch_active_component_members}

```python
fetch_active_component_members(transaction:GraphStoreTransaction, seed_ids:Sequence[str], job_id:str | None) -> list[Component]
```

Return each active-match component reached from the seeds, once.

All seeds grow together: each step reads the neighbours of every open
frontier in one query, so the number of reads follows the depth of the
components and not the number of seeds. The reached edges are then split
into components in memory, so seeds that share a component are reported on
it once.

**Parameters:**

- **transaction** (<code>[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)</code>) – The transaction to read in.
- **seed_ids** (<code>Sequence\[str\]</code>) – Ids of the entities to start from.
- **job_id** (<code>str | None</code>) – The in-flight job's id, or None outside a job.

**Returns:**

- <code>list\[[Component](Component.md)\]</code> – One component per distinct component of visible seeds, in seed order.
- <code>list\[[Component](Component.md)\]</code> – A visible seed with no matches is a component of one. An invisible
- <code>list\[[Component](Component.md)\]</code> – seed has no component.
