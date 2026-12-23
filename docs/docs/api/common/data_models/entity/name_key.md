---
title: agrag.common.data_models.entity.name_key
sidebar_label: name_key
---

# `agrag.common.data_models.entity.name_key` \{#agrag-common-data_models-entity-name_key}

```python
name_key(label:str, name:str) -> str
```

Return the label and normalized name, without a passage or occurrence.

**Parameters:**

- **label** (<code>str</code>) – The entity's type label.
- **name** (<code>str</code>) – The name as written in the passage. It is normalized here.

**Returns:**

- <code>str</code> – The part of the raw key that names the thing, shared by every passage.
