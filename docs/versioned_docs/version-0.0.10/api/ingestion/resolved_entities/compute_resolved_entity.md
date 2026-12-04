---
title: agrag.ingestion.resolved_entities.compute_resolved_entity
sidebar_label: compute_resolved_entity
---

# `agrag.ingestion.resolved_entities.compute_resolved_entity` \{#agrag-ingestion-resolved_entities-compute_resolved_entity}

```python
compute_resolved_entity(members:list[Entity], schema:GraphSchema, *, tracer:Tracer | None = None, llm_enabled:bool = True) -> ResolvedEntity
```

Compute a resolved entity from its current member data only.
