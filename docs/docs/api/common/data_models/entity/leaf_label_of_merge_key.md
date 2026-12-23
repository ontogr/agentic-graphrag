---
title: agrag.common.data_models.entity.leaf_label_of_merge_key
sidebar_label: leaf_label_of_merge_key
---

# `agrag.common.data_models.entity.leaf_label_of_merge_key` \{#agrag-common-data_models-entity-leaf_label_of_merge_key}

```python
leaf_label_of_merge_key(merge_key:str) -> str
```

Return the label that prefixes a merge key, the entity's own type.

**Parameters:**

- **merge_key** (<code>str</code>) – A stored merge key as built by `raw_entity_key`.

**Returns:**

- <code>str</code> – The leaf label before the first colon.
