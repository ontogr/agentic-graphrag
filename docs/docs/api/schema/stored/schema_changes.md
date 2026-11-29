---
title: agrag.schema.stored.schema_changes
sidebar_label: schema_changes
---

# `agrag.schema.stored.schema_changes` \{#agrag-schema-stored-schema_changes}

```python
schema_changes(stored:GraphSchema, new:GraphSchema) -> list[str]
```

Return one line per removal or tightening that `new` makes to `stored`.

Additions and description edits are not reported. Type, parent, property,
enum, pattern, cardinality and symmetry changes that narrow what the stored
schema allows are reported in stored declaration order.

**Parameters:**

- **stored** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema currently stored in the graph.
- **new** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema an `open` call was given.

**Returns:**

- <code>list\[str\]</code> – One line per refused change. Empty when the change is allowed.
