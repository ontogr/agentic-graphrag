---
title: agrag.common.data_models.relation.current_text_ids
sidebar_label: current_text_ids
---

# `agrag.common.data_models.relation.current_text_ids` \{#agrag-common-data_models-relation-current_text_ids}

```python
current_text_ids(stored:Sequence[str]) -> set[UUID]
```

Return the ids of the stored texts that are not marked out of date.

**Parameters:**

- **stored** (<code>Sequence\[str\]</code>) – The entries of the `_texts` property of a relation.

**Returns:**

- <code>set\[UUID\]</code> – The text ids of the entries that do not start with the out-of-date mark.
