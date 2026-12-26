---
title: agrag.ingestion.graph.check_graph_is_current
sidebar_label: check_graph_is_current
---

# `agrag.ingestion.graph.check_graph_is_current` \{#agrag-ingestion-graph-check_graph_is_current}

```python
check_graph_is_current(graph_store:GraphStore) -> None
```

Raise GraphNeedsRebuildError when the graph predates extraction ids.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The connected store that holds the graph.

**Raises:**

- <code>[GraphNeedsRebuildError](../errors/GraphNeedsRebuildError.md)</code> – A mention holds an entity with no extraction id.
