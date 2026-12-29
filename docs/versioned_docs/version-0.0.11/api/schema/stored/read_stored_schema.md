---
title: agrag.schema.stored.read_stored_schema
sidebar_label: read_stored_schema
---

# `agrag.schema.stored.read_stored_schema` \{#agrag-schema-stored-read_stored_schema}

```python
read_stored_schema(graph_store:GraphStore, *, timeout:float | None = None) -> GraphSchema | None
```

Return the schema stored in the graph, or None when none was stored.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The store to read the singleton record from.
- **timeout** (<code>float | None</code>) – Server-side transaction timeout in seconds. None uses the
  server's default.

**Returns:**

- <code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md) | None</code> – The stored schema, or None when the record does not exist.
