---
title: agrag.ingestion.resolve.resolution.resolve_batch
sidebar_label: resolve_batch
---

# `agrag.ingestion.resolve.resolution.resolve_batch` \{#agrag-ingestion-resolve-resolution-resolve_batch}

```python
resolve_batch(mentions:list[ExtractedEntity], *, graph_store:GraphStore, tracer:Tracer | None, job_id:UUID | str | None = None) -> BatchResolution
```

Find the persisted raw entity of each mention in one extraction batch.

Mentions are not compared with each other or with candidates here. Each
mention is one name in one passage, so only the exact lookup and the
grouping by raw key run.

**Parameters:**

- **mentions** (<code>list\[[ExtractedEntity](../../../common/data_models/extraction/ExtractedEntity.md)\]</code>) – The batch's extracted mentions.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Where the exact-match read runs.
- **tracer** (<code>Tracer | None</code>) – Opens the exact-match span.
- **job_id** (<code>UUID | str | None</code>) – The in-flight Cutover Job's id for the exact-match read.

**Returns:**

- <code>[BatchResolution](BatchResolution.md)</code> – The exact matches and exact groups. `result` is None.
