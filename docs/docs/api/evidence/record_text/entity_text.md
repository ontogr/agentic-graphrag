---
title: agrag.evidence.record_text.entity_text
sidebar_label: entity_text
---

# `agrag.evidence.record_text.entity_text` \{#agrag-evidence-record_text-entity_text}

```python
entity_text(view:EvidenceView, entity:DiscoveredEntity, links:Expansion) -> tuple[str, bool]
```

Return everything stored about an entity, with the number of its links.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that gives the handles.
- **entity** (<code>[DiscoveredEntity](../../common/data_models/discovery/DiscoveredEntity.md)</code>) – The entity.
- **links** (<code>[Expansion](../../common/data_models/expansion/Expansion-ref.md)</code>) – Its expansion with the `assertion`, `participant`, `holder` and
  `mention` connections.

**Returns:**

- <code>tuple\[str, bool\]</code> – The text, and whether every kind of link could be read.
