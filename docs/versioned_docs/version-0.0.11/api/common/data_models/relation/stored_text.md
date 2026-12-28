---
title: agrag.common.data_models.relation.stored_text
sidebar_label: stored_text
---

# `agrag.common.data_models.relation.stored_text` \{#agrag-common-data_models-relation-stored_text}

```python
stored_text(text_id:UUID, vector:Sequence[float] | None = None) -> str
```

Return one text of a relation as the relation stores it.

**Parameters:**

- **text_id** (<code>UUID</code>) – The id from `relation_text_id`.
- **vector** (<code>Sequence\[float\] | None</code>) – The embedding of the text, stored with the id as float32 values. None
  stores the id alone, when the vector lives in the external store.

**Returns:**

- <code>str</code> – The id, or the id, a space, and the vector as base64 of little-endian float32
- <code>str</code> – values.
