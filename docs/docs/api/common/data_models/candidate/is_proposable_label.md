---
title: agrag.common.data_models.candidate.is_proposable_label
sidebar_label: is_proposable_label
---

# `agrag.common.data_models.candidate.is_proposable_label` \{#agrag-common-data_models-candidate-is_proposable_label}

```python
is_proposable_label(label:str, kind:Literal['entity', 'relation'], schema:GraphSchema) -> bool
```

Return whether a new type label can be saved as a candidate.

The check reuses the identifier validation applied to Cypher labels and
relationship types, then rejects labels the graph writes itself and labels
the schema already declares. The import is local because the validator
module imports `CANDIDATE_LABEL` from this one.

**Parameters:**

- **label** (<code>str</code>) – The type label the model proposed.
- **kind** (<code>Literal['entity', 'relation']</code>) – Whether the label names an entity type or a relation type.
- **schema** (<code>[GraphSchema](../graph_schema/GraphSchema.md)</code>) – The schema whose declared labels are excluded.

**Returns:**

- <code>bool</code> – `True` when the label may name a proposed type.
