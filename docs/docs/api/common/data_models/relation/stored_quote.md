---
title: agrag.common.data_models.relation.stored_quote
sidebar_label: stored_quote
---

# `agrag.common.data_models.relation.stored_quote` \{#agrag-common-data_models-relation-stored_quote}

```python
stored_quote(chunk_id:UUID, quote:str) -> str
```

Return one quote as a relation stores it, after the id of its chunk.

**Parameters:**

- **chunk_id** (<code>UUID</code>) – The id of the chunk that holds the quote.
- **quote** (<code>str</code>) – The words of that chunk.

**Returns:**

- <code>str</code> – The chunk id and the quote, separated by one space.
