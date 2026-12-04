---
title: agrag.common.data_models.document_run.build_run_status
sidebar_label: build_run_status
---

# `agrag.common.data_models.document_run.build_run_status` \{#agrag-common-data_models-document_run-build_run_status}

```python
build_run_status(*, document_key:str, state:DocumentRunState, cause:str | None, waiting:str | None, units:int, done:int, failed:int) -> DocumentRunStatus
```

Build the public status of a run from its state and unit counts.

**Parameters:**

- **document_key** (<code>str</code>) – The key of the document the run saves.
- **state** (<code>[DocumentRunState](DocumentRunState.md)</code>) – The lifecycle state of the run.
- **cause** (<code>str | None</code>) – The message that stopped the run, or None.
- **waiting** (<code>str | None</code>) – Why the last attempt could not proceed, or None.
- **units** (<code>int</code>) – How many chunks the run saves in total.
- **done** (<code>int</code>) – How many of those chunks are saved.
- **failed** (<code>int</code>) – How many chunks failed on every attempt.

**Returns:**

- <code>[DocumentRunStatus](DocumentRunStatus.md)</code> – The status, with the call that moves the run on.
