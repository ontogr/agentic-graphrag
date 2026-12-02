---
title: agrag.evidence.run_status.attach_run_statuses
sidebar_label: attach_run_statuses
---

# `agrag.evidence.run_status.attach_run_statuses` \{#agrag-evidence-run_status-attach_run_statuses}

```python
attach_run_statuses(graph_store:GraphStore, summaries:Sequence[DocumentSummary]) -> list[DocumentSummary]
```

Return the summaries with the unfinished run of each document attached.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The store that holds the runs.
- **summaries** (<code>Sequence\[[DocumentSummary](../../common/data_models/document/DocumentSummary.md)\]</code>) – The document summaries to complete.

**Returns:**

- <code>list\[[DocumentSummary](../../common/data_models/document/DocumentSummary.md)\]</code> – One summary per input, in the same order, with `run` set when the
- <code>list\[[DocumentSummary](../../common/data_models/document/DocumentSummary.md)\]</code> – document's run is unfinished and None otherwise.
