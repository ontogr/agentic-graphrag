---
title: agrag.ingestion.resolved_entities.compute_resolved_entity
sidebar_label: compute_resolved_entity
---

# `agrag.ingestion.resolved_entities.compute_resolved_entity` \{#agrag-ingestion-resolved_entities-compute_resolved_entity}

```python
compute_resolved_entity(members:list[Entity], schema:GraphSchema) -> ResolvedEntity
```

Compute a resolved entity from its current member data only.

The description joins the members in the order given, so callers pass the
members in text order. The stored member ids are sorted by id.
