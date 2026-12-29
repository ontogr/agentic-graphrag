---
title: agrag.ingestion.errors.GraphNeedsRebuildError
sidebar_label: GraphNeedsRebuildError
---

# `agrag.ingestion.errors.GraphNeedsRebuildError` \{#agrag-ingestion-errors-GraphNeedsRebuildError}

```python
GraphNeedsRebuildError() -> None
```

Bases: <code>Exception</code>

The graph was built by an older version and cannot be opened.

The message says what to do: build a new graph from the documents and leave
this graph unchanged. The graph is never converted in place.
