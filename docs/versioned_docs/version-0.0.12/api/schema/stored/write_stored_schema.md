---
title: agrag.schema.stored.write_stored_schema
sidebar_label: write_stored_schema
---

# `agrag.schema.stored.write_stored_schema` \{#agrag-schema-stored-write_stored_schema}

```python
write_stored_schema(graph_store:GraphStore, schema:GraphSchema, *, expected_fingerprint:str | None = None) -> None
```

Publish `schema` as the graph's current schema.

The publication is a compare-and-swap against `expected_fingerprint`.
A writer that observed a schema publishes only while that schema is still
stored; a first publication passes no expected fingerprint and creates the
singleton record. The id uniqueness constraint makes concurrent first
publications and stale writers fail instead of leaving two records or
overwriting a newer one.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The store that receives the record.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema to store.
- **expected_fingerprint** (<code>str | None</code>) – The fingerprint the writer observed, or None for
  a first publication.

**Raises:**

- <code>[StaleSchemaError](../errors/StaleSchemaError.md)</code> – The stored schema no longer matches what the writer
  expected, so the caller must reopen against the current schema.
