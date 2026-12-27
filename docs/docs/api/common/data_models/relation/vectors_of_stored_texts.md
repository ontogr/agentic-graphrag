---
title: agrag.common.data_models.relation.vectors_of_stored_texts
sidebar_label: vectors_of_stored_texts
---

# `agrag.common.data_models.relation.vectors_of_stored_texts` \{#agrag-common-data_models-relation-vectors_of_stored_texts}

```python
vectors_of_stored_texts(stored:Sequence[str]) -> dict[UUID, list[float]]
```

Return the vector of each stored text that carries one.

**Parameters:**

- **stored** (<code>Sequence\[str\]</code>) – The entries of the `_texts` property of a relation.

**Returns:**

- <code>dict\[UUID, list\[float\]\]</code> – The vectors by text id. Entries that keep only the id, out-of-date or not,
- <code>dict\[UUID, list\[float\]\]</code> – are left out.
