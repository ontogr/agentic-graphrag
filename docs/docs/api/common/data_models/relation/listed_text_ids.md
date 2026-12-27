---
title: agrag.common.data_models.relation.listed_text_ids
sidebar_label: listed_text_ids
---

# `agrag.common.data_models.relation.listed_text_ids` \{#agrag-common-data_models-relation-listed_text_ids}

```python
listed_text_ids(stored:Sequence[str]) -> set[UUID]
```

Return the ids of every stored text, including the ones marked out of date.

A lone mark names no text, so it contributes no id.

**Parameters:**

- **stored** (<code>Sequence\[str\]</code>) – The entries of the `_texts` property of a relation.

**Returns:**

- <code>set\[UUID\]</code> – The text ids of the entries, with the out-of-date mark removed.
