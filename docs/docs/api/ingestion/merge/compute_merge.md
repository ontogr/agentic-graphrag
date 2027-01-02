---
title: agrag.ingestion.merge.compute_merge
sidebar_label: compute_merge
---

# `agrag.ingestion.merge.compute_merge` \{#agrag-ingestion-merge-compute_merge}

```python
compute_merge(*, existing_entities:list[Entity], mentions:list[ExtractedEntity], schema:GraphSchema, rules:PropertyRules | None = None) -> MergePlan
```

Compute how existing_entities and mentions combine into one Entity.

No storage is touched. Zero existing entities produces a brand-new Entity.
One produces an updated copy folding in the mentions. Two or more picks a
canonical entity for the survivor identity. The others contribute
property values and accepted merge-key aliases.

**Parameters:**

- **existing_entities** (<code>list\[[Entity](../../common/data_models/entity/Entity-ref.md)\]</code>) – Already-persisted entities this call reconciles.
- **mentions** (<code>list\[[ExtractedEntity](../../common/data_models/extraction/ExtractedEntity.md)\]</code>) – Fresh ExtractedEntity mentions to fold in.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Used to look up the entity type's declared properties for the
  canonical-id schema-completeness check.
- **rules** (<code>[PropertyRules](PropertyRules.md) | None</code>) – Per-property conflict resolution. Defaults to keep_first. The
  name is always a single string: under merge_all it takes the
  canonical entity's name, or the first mention's when none exists.

**Returns:**

- <code>[MergePlan](MergePlan.md)</code> – The computed MergePlan.

**Raises:**

- <code>ValueError</code> – existing_entities and mentions are both empty, or their
  labels disagree.
