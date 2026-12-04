---
title: agrag.vectordb.placement.validate_placement
sidebar_label: validate_placement
---

# `agrag.vectordb.placement.validate_placement` \{#agrag-vectordb-placement-validate_placement}

```python
validate_placement(graph_store:GraphStore, *, vector_store:VectorStore | None, dimensions:int, distance:Distance, embedding_model:str, probe_vector:list[float], record_placement_if_missing:bool) -> None
```

Compare the graph's placement with the embedder used to open it.

The store, collection prefix, dimensions, distance, and embedding model
name must all match a recorded placement, and the recorded probe vector
must agree with the embedder's output for `PROBE_TEXT`. A graph that
holds vectors but has no placement is refused. A graph without vectors may
claim the identity when `record_placement_if_missing` is true, including
when its record predates the embedding identity fields. A read-only check defers the
identity comparison until a writer can claim that older record. A writer
whose claim loses to another checks the identity of the winning record.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph that holds the placement record.
- **vector_store** (<code>[VectorStore](../base/VectorStore.md) | None</code>) – The external store in use, or None for graph-native
  indexes.
- **dimensions** (<code>int</code>) – The dimensions of the embedding in use.
- **distance** (<code>[Distance](../../common/data_models/vector_record/Distance.md)</code>) – The distance metric of the embedding in use.
- **embedding_model** (<code>str</code>) – Name of the embedding model in use.
- **probe_vector** (<code>list\[float\]</code>) – This embedder's embedding of `PROBE_TEXT`.
- **record_placement_if_missing** (<code>bool</code>) – Whether to record placement when none exists.

**Raises:**

- <code>[VectorPlacementError](../errors/VectorPlacementError.md)</code> – A field or the probe differs from the stored
  placement, or the graph has content without a placement record.
