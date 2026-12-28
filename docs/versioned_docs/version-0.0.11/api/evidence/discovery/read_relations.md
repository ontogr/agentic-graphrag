---
title: agrag.evidence.discovery.read_relations
sidebar_label: read_relations
---

# `agrag.evidence.discovery.read_relations` \{#agrag-evidence-discovery-read_relations}

```python
read_relations(store:GraphStore, resolved:ResolvedScope, schema:GraphSchema, timeout:float | None, *, choice:RelationChoice | None = None, ids:Collection[str] = (), symmetric:bool | None = None, ends_of:EndReader | None = None) -> list[DiscoveredRelation]
```

Return every relation that a current passage in scope states, by id.

A symmetric relation that is stored once each way gives two relations, each with
the `mirror_id` of the other. `without_mirrors` keeps one of them.

`choice` and `ids` keep the relations that `asserted_relations_query`
describes. `symmetric` keeps only the types that are, or are not, symmetric. With
`ends_of`, the ends are read by it, and no passage text is loaded.
