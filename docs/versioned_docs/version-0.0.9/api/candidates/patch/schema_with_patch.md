---
title: agrag.candidates.patch.schema_with_patch
sidebar_label: schema_with_patch
---

# `agrag.candidates.patch.schema_with_patch` \{#agrag-candidates-patch-schema_with_patch}

```python
schema_with_patch(schema:GraphSchema, patch:SchemaPatch, *, version:str | None = None) -> GraphSchema
```

Validate the schema produced by an additive candidate patch.

**Parameters:**

- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Current schema the patch was planned against.
- **patch** (<code>[SchemaPatch](../../common/data_models/candidate_review/SchemaPatch.md)</code>) – Entity, relation, and property additions.
- **version** (<code>str | None</code>) – New version. None increments a numeric version.

**Raises:**

- <code>ValueError</code> – The patch has a different base or needs an explicit version.
