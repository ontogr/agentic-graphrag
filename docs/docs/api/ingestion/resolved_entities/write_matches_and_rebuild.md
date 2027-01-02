---
title: agrag.ingestion.resolved_entities.write_matches_and_rebuild
sidebar_label: write_matches_and_rebuild
---

# `agrag.ingestion.resolved_entities.write_matches_and_rebuild` \{#agrag-ingestion-resolved_entities-write_matches_and_rebuild}

```python
write_matches_and_rebuild(decisions:list[MatchDecision], *, graph_store:GraphStore, schema:GraphSchema, members:list[Entity], model_blocks:Sequence[tuple[UUID, UUID]] = (), remove_pairs:Sequence[tuple[UUID, UUID]] = (), pending_check:Callable[[GraphStoreTransaction], Awaitable[None]] | None = None, all_or_nothing:bool = False, on_written:Callable[[GraphStoreTransaction], Awaitable[None]] | None = None) -> RebuildResult
```

Persist admitted matches, remove others, and rebuild the groups they change.

Each decision is checked against the group it would join. A decision that
would join a keep apart pair, or a group whose names carry conflicting
numbers, is refused before any edge is written. Matches between the two ends
of a `remove_pairs` entry are deactivated. The check then uses the groups
as they are without those matches, so two ends that stay connected through
another entity remain one group.

The checks, matches, removals and resolved entities are written in one
transaction. Each group that still has two or more entities gets a resolved
entity. An entity left alone has none.

With `all_or_nothing`, the admission check runs before any write, and
a refused decision leaves the store unchanged.

**Parameters:**

- **decisions** (<code>list\[[MatchDecision](MatchDecision.md)\]</code>) – The confirmed matches to persist. May be empty when
  `remove_pairs` is given.
- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where matches and resolved entities are written.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema the members belong to.
- **members** (<code>list\[[Entity](../../common/data_models/entity/Entity-ref.md)\]</code>) – The component members the resolved node is computed from.
- **model_blocks** (<code>Sequence\[tuple\[UUID, UUID\]\]</code>) – Fresh no-match pairs to record as model blocks before
  the admission check runs.
- **remove_pairs** (<code>Sequence\[tuple\[UUID, UUID\]\]</code>) – Pairs of entities whose active match this call
  deactivates, in either direction.
- **pending_check** (<code>Callable\[\[[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)\], Awaitable[None]\] | None</code>) – Runs in that transaction under the match write lock,
  before the first write. It raises to abort the write.
- **all_or_nothing** (<code>bool</code>) – When True and a decision is refused, nothing is
  written. The result then holds only `refused_decisions`.
- **on_written** (<code>Callable\[\[[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)\], Awaitable[None]\] | None</code>) – Runs last in the same transaction, after the resolved
  entities are written. It is skipped when a decision was refused and
  no resolved entity was rebuilt.

**Returns:**

- <code>[RebuildResult](RebuildResult.md)</code> – The rebuilt resolved entities and the decisions the admission check
- <code>[RebuildResult](RebuildResult.md)</code> – refused.

**Raises:**

- <code>ValueError</code> – No decisions and no removed pairs are supplied, or a
  decision references a member outside the supplied component.
