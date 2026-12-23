---
title: agrag.common.data_models.entity.raw_entity_key
sidebar_label: raw_entity_key
---

# `agrag.common.data_models.entity.raw_entity_key` \{#agrag-common-data_models-entity-raw_entity_key}

```python
raw_entity_key(label:str, name:str, chunk_id:UUID | None, occurrence:int = 1, *, extraction_id:str | None = None) -> str
```

Return the key of one name in one extraction of one passage.

The key is the label, the normalized name and the passage id, so equal
names in different passages have different keys. The extraction id
separates two replies for the same passage, so a re-extraction gets
new keys. The n-th entity of one label and name in a reply gets `#n`
at the end. Without a passage the key is the label and the normalized
name only.

**Parameters:**

- **label** (<code>str</code>) – The entity's type label.
- **name** (<code>str</code>) – The name as written in the passage. It is normalized here.
- **chunk_id** (<code>UUID | None</code>) – The passage the name comes from, or None.
- **occurrence** (<code>int</code>) – Which entity of this label and name in the reply this is.
- **extraction_id** (<code>str | None</code>) – The id of the reply the name comes from, or None.

**Returns:**

- <code>str</code> – The merge key of the raw entity.
