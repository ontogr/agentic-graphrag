---
title: agrag.evidence.discovery.read_members
sidebar_label: read_members
---

# `agrag.evidence.discovery.read_members` \{#agrag-evidence-discovery-read_members}

```python
read_members(store:GraphStore, resolved:ResolvedScope, timeout:float | None, entity_ids:Collection[str] | None = None, *, vectors:bool = True) -> dict[str, Member]
```

Return the entities in scope by id, or only those with the given ids.
