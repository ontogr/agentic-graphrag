---
title: agrag.evidence.run_status.unfinished_run_statuses
sidebar_label: unfinished_run_statuses
---

# `agrag.evidence.run_status.unfinished_run_statuses` \{#agrag-evidence-run_status-unfinished_run_statuses}

```python
unfinished_run_statuses(graph_store:GraphStore, document_keys:Iterable[str]) -> dict[str, DocumentRunStatus]
```

Return the status of each key's unfinished run, keyed by document key.

A key whose run is complete, or that has no run, is absent from the result.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The store that holds the runs.
- **document_keys** (<code>Iterable\[str\]</code>) – The keys to look up. Duplicates are ignored.

**Returns:**

- <code>dict\[str, [DocumentRunStatus](../../common/data_models/document_run/DocumentRunStatus.md)\]</code> – The status of each unfinished run among the keys.
