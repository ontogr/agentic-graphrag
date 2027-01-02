---
title: agrag.ingestion.resolved_entities.prune_orphaned_entities
sidebar_label: prune_orphaned_entities
---

# `agrag.ingestion.resolved_entities.prune_orphaned_entities` \{#agrag-ingestion-resolved_entities-prune_orphaned_entities}

```python
prune_orphaned_entities(candidate_entity_ids:list[UUID], *, graph_store:GraphStore) -> PruningResult
```

Delete candidates with no open-chunk evidence and report their groups.

A candidate mentioned by any chunk with an open HAS_PART edge keeps its
node. Any other candidate is deleted with its incident edges, and its merge
aliases are deleted too, so re-ingesting a pruned name starts clean instead
of colliding with an alias that points at a missing node.

Before the delete, remaining members that only the deleted entities
connected are matched to each other, so a group stays together when the
entity that linked it is removed. The relink and the delete run in one
transaction under the match write lock. Pairs kept apart, and pairs with an
inactive match, are never matched.

A group that loses every member is deleted. The remaining members of the
other groups are returned as `seed_ids`, and the caller rebuilds those
groups. They are first recorded on the job that prunes, so a run that stops
after the delete can still find the groups.

Only the supplied candidates are ever deleted. Evidence is checked per
candidate id, never with a graph-wide scan.
