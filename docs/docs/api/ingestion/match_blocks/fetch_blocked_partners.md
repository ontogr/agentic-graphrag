---
title: agrag.ingestion.match_blocks.fetch_blocked_partners
sidebar_label: fetch_blocked_partners
---

# `agrag.ingestion.match_blocks.fetch_blocked_partners` \{#agrag-ingestion-match_blocks-fetch_blocked_partners}

```python
fetch_blocked_partners(graph_store:GraphStore | GraphStoreTransaction, entity_ids:Sequence[UUID], *, pending_job_id:str | None = None) -> dict[UUID, set[UUID]]
```

Return keep apart partners among the given entities.
