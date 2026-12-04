---
title: agrag.ingestion.client_work.matches.store_unverified_matches
sidebar_label: store_unverified_matches
---

# `agrag.ingestion.client_work.matches.store_unverified_matches` \{#agrag-ingestion-client_work-matches-store_unverified_matches}

```python
store_unverified_matches(graph_store:GraphStore, pairs:Sequence[UnverifiedPair], *, pending_job_id:str | None = None, reopen_uncertain:bool = False) -> int
```

Write undecided pairs for clients, without resetting checked pairs.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store holding the two entities of each pair.
- **pairs** (<code>Sequence\[[UnverifiedPair](../../../common/data_models/client_enrichment/UnverifiedPair.md)\]</code>) – Undecided pairs to store.
- **pending_job_id** (<code>str | None</code>) – In-flight job id when the write runs inside a job.
- **reopen_uncertain** (<code>bool</code>) – Reopen checked uncertain pairs during explicit review.

**Returns:**

- <code>int</code> – The number of pairs submitted.
