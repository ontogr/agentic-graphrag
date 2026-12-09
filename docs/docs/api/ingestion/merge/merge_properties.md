---
title: agrag.ingestion.merge.merge_properties
sidebar_label: merge_properties
---

# `agrag.ingestion.merge.merge_properties` \{#agrag-ingestion-merge-merge_properties}

```python
merge_properties(property_sources:list[dict[str, object]], rules:PropertyRules) -> tuple[dict[str, object], list[ConflictRecord]]
```

Return field-resolved properties and records of every real conflict.

**Parameters:**

- **property_sources** (<code>list\[dict\[str, object\]\]</code>) – One dict per source entity/mention, keyed by field.
- **rules** (<code>[PropertyRules](PropertyRules.md)</code>) – The per-property rule table.

**Returns:**

- <code>tuple\[dict\[str, object\], list\[[ConflictRecord](ConflictRecord.md)\]\]</code> – The resolved properties and conflict records.
