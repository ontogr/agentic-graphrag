---
title: agrag.candidates.patch.write_schema_file
sidebar_label: write_schema_file
---

# `agrag.candidates.patch.write_schema_file` \{#agrag-candidates-patch-write_schema_file}

```python
write_schema_file(schema:GraphSchema, path:Path, *, overwrite:bool = False) -> Path
```

Publish a complete YAML schema in the destination directory.

**Parameters:**

- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Schema to serialize.
- **path** (<code>Path</code>) – Destination path.
- **overwrite** (<code>bool</code>) – Whether to replace an existing file atomically.

**Raises:**

- <code>FileExistsError</code> – A destination exists and overwrite is false.
- <code>OSError</code> – The file could not be written or published.
