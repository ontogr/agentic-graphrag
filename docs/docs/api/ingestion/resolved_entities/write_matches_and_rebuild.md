---
title: agrag.ingestion.resolved_entities.write_matches_and_rebuild
sidebar_label: write_matches_and_rebuild
---

# `agrag.ingestion.resolved_entities.write_matches_and_rebuild` \{#agrag-ingestion-resolved_entities-write_matches_and_rebuild}

```python
write_matches_and_rebuild(decisions:list[MatchDecision], *, graph_store:GraphStore, schema:GraphSchema, members:list[Entity], pending_job_id:str | None = None, deferred:DeferredWrites | None = None, vector_sync:VectorSync | None = None, model_blocks:Sequence[tuple[UUID, UUID]] = (), pending_check:Callable[[GraphStoreTransaction], Awaitable[None]] | None = None, all_or_nothing:bool = False, on_written:Callable[[GraphStoreTransaction], Awaitable[None]] | None = None) -> RebuildResult
```

Persist admitted matches and rebuild each component they change.

Decisions that would join a keep apart pair, or groups with different
number tokens, are refused before any edge is written. The refetch after
the admitted writes can return parts that are no longer connected, and
each part gets its own resolved entity.

Outside a job, the checks, matches and resolved entities are written in
one transaction. For a job's writes they use two transactions, with the
resolved-entity summaries between them so a slow summary does not hold
the job's lock.

With `all_or_nothing`, the admission check runs before any write, and
a refused decision leaves the store unchanged.

**Parameters:**

- **decisions** (<code>list\[[MatchDecision](MatchDecision.md)\]</code>) – The confirmed matches to persist.
- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where matches and resolved entities are written.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema the members belong to.
- **members** (<code>list\[[Entity](../../common/data_models/entity/Entity-ref.md)\]</code>) – The component members the resolved node is computed from.
- **pending_job_id** (<code>str | None</code>) – The in-flight Cutover Job's id, tagging the writes
  until that job commits. None writes untagged rows.
- **deferred** (<code>[DeferredWrites](../../common/data_models/graph_record/DeferredWrites.md) | None</code>) – Receives writes over committed rows. Required when
  `pending_job_id` is set.
- **vector_sync** (<code>[VectorSync](../vector_sync/VectorSync.md) | None</code>) – Removes stale resolved-entity vectors when set.
- **model_blocks** (<code>Sequence\[tuple\[UUID, UUID\]\]</code>) – Fresh no-match pairs to record as model blocks before
  the admission check runs.
- **pending_check** (<code>Callable\[\[[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)\], Awaitable[None]\] | None</code>) – Runs in that transaction under the match write lock,
  before the first write. It raises to abort the write.
- **all_or_nothing** (<code>bool</code>) – When True and a decision is refused, nothing is
  written. The result then holds only `refused_decisions`. Not
  for a job's writes.
- **on_written** (<code>Callable\[\[[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)\], Awaitable[None]\] | None</code>) – Runs in the same transaction after the resolved entities
  are written. It is skipped when nothing was written. Not for a
  job's writes.

**Returns:**

- <code>[RebuildResult](RebuildResult.md)</code> – The rebuilt resolved entities, the derived ids replaced, and the
- <code>[RebuildResult](RebuildResult.md)</code> – decisions the admission check refused.

**Raises:**

- <code>ValueError</code> – No decisions are supplied, a decision references a
  member outside the supplied component, or `pending_job_id` is
  set and `deferred` is None, or `pending_job_id` is set with
  `all_or_nothing` or `on_written`.
- <code>[GraphStoreFenceError](../../graphdb/errors/GraphStoreFenceError.md)</code> – The job no longer holds a live lease. Raised under
  every error policy.
- <code>[ResolvedEntityWriteError](ResolvedEntityWriteError.md)</code> – A job's matches were written but its
  resolved entity was not. The caller must fail the job.
