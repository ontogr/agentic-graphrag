---
title: agrag.common.data_models.relation.relation_text_id
sidebar_label: relation_text_id
---

# `agrag.common.data_models.relation.relation_text_id` \{#agrag-common-data_models-relation-relation_text_id}

```python
relation_text_id(relation_id:str, text:str) -> UUID
```

Return the id of one text of a relation.

The id changes with the text, so a stored vector that is found by it is the
vector of that exact text.

**Parameters:**

- **relation_id** (<code>str</code>) – The id of the relation that has the text.
- **text** (<code>str</code>) – The text, as the search builds it.

**Returns:**

- <code>UUID</code> – A UUID that is the same for the same relation and text.
