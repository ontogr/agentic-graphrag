---
title: agrag.evidence.discovery.read_endpoints
sidebar_label: read_endpoints
---

# `agrag.evidence.discovery.read_endpoints` \{#agrag-evidence-discovery-read_endpoints}

```python
read_endpoints(store:GraphStore, resolved:ResolvedScope, schema:GraphSchema, stored_ids:Collection[str], timeout:float | None) -> dict[str, RelationEndpoint]
```

Return the named ends that are in scope, by stored entity id.
