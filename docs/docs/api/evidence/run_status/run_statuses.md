---
title: agrag.evidence.run_status.run_statuses
sidebar_label: run_statuses
---

# `agrag.evidence.run_status.run_statuses` \{#agrag-evidence-run_status-run_statuses}

```python
run_statuses(graph_store:GraphStore, document_keys:Iterable[str]) -> dict[str, DocumentRunStatus]
```

Return the status of each key's run, keyed by document key.

A complete run is included, so its chunk counts stay readable. A key that
has no run is absent from the result.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The store that holds the runs.
- **document_keys** (<code>Iterable\[str\]</code>) – The keys to look up. Duplicates are ignored.

**Returns:**

- <code>dict\[str, [DocumentRunStatus](../../common/data_models/document_run/DocumentRunStatus.md)\]</code> – The status of each run among the keys.
