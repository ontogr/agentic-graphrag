---
title: agrag.evidence.discovery.relations_by_id
sidebar_label: relations_by_id
---

# `agrag.evidence.discovery.relations_by_id` \{#agrag-evidence-discovery-relations_by_id}

```python
relations_by_id(store:GraphStore, resolved:ResolvedScope, schema:GraphSchema, timeout:float | None, relation_ids:Collection[str], *, ends_of:EndReader | None = None) -> dict[str, DiscoveredRelation]
```

Return the visible relation of each id. Both ids of a mirrored one give it.
