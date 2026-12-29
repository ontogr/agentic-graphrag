---
title: agrag.schema.stored.require_stored_schema
sidebar_label: require_stored_schema
---

# `agrag.schema.stored.require_stored_schema` \{#agrag-schema-stored-require_stored_schema}

```python
require_stored_schema(graph_store:GraphStore, *, timeout:float | None = None) -> GraphSchema
```

Return the stored schema, raising when the graph has none.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The store to read the singleton record from.
- **timeout** (<code>float | None</code>) – Server-side transaction timeout in seconds. None uses the
  server's default.

**Returns:**

- <code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code> – The stored schema.

**Raises:**

- <code>[StoredSchemaMissingError](../errors/StoredSchemaMissingError.md)</code> – The graph has no stored schema.
