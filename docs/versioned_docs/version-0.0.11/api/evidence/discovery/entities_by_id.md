---
title: agrag.evidence.discovery.entities_by_id
sidebar_label: entities_by_id
---

# `agrag.evidence.discovery.entities_by_id` \{#agrag-evidence-discovery-entities_by_id}

```python
entities_by_id(store:GraphStore, resolved:ResolvedScope, schema:GraphSchema, timeout:float | None, entity_ids:Collection[str]) -> dict[str, DiscoveredEntity]
```

Return the visible entity of each id, as discovery returns it.
