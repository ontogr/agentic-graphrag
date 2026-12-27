---
title: agrag.common.data_models.relation.stored_text
sidebar_label: stored_text
---

# `agrag.common.data_models.relation.stored_text` \{#agrag-common-data_models-relation-stored_text}

```python
stored_text(text_id:UUID, vector:Sequence[float]) -> str
```

Return one text of a relation as the relation stores it, with its vector.

**Parameters:**

- **text_id** (<code>UUID</code>) – The id from `relation_text_id`.
- **vector** (<code>Sequence\[float\]</code>) – The embedding of the text. Values are stored as float32.

**Returns:**

- <code>str</code> – The id, a space, and the vector as base64 of little-endian float32 values.
