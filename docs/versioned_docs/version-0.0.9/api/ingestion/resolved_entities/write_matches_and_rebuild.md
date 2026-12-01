---
title: agrag.ingestion.resolved_entities.write_matches_and_rebuild
sidebar_label: write_matches_and_rebuild
---

# `agrag.ingestion.resolved_entities.write_matches_and_rebuild` \{#agrag-ingestion-resolved_entities-write_matches_and_rebuild}

```python
write_matches_and_rebuild(decisions:list[MatchDecision], *, graph_store:GraphStore, schema:GraphSchema, members:list[Entity], pending_job_id:str | None = None, deferred:DeferredWrites | None = None, tracer:Tracer | None = None, vector_sync:VectorSync | None = None, model_blocks:Sequence[tuple[UUID, UUID]] = (), llm_enabled:bool = True, pending_pair_id:str | None = None, pending_check:Callable[[GraphStoreTransaction], Awaitable[None]] | None = None) -> RebuildResult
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

**Parameters:**

- **decisions** (<code>list\[[MatchDecision](MatchDecision.md)\]</code>) – The confirmed matches to persist.
- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where matches and resolved entities are written.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema the members belong to.
- **members** (<code>list\[[Entity](../../common/data_models/entity/Entity-ref.md)\]</code>) – The component members the resolved node is computed from.
- **pending_job_id** (<code>str | None</code>) – The in-flight Cutover Job's id, tagging the writes
  until that job commits. None writes untagged rows.
- **deferred** (<code>[DeferredWrites](../../common/data_models/graph_record/DeferredWrites.md) | None</code>) – Receives writes over committed rows. Required when
  `pending_job_id` is set.
- **tracer** (<code>Tracer | None</code>) – Passed to description summarization.
- **vector_sync** (<code>[VectorSync](../vector_sync/VectorSync.md) | None</code>) – Removes stale resolved-entity vectors when set.
- **model_blocks** (<code>Sequence\[tuple\[UUID, UUID\]\]</code>) – Fresh no-match pairs to record as model blocks before
  the admission check runs.
- **llm_enabled** (<code>bool</code>) – Whether a model may summarize the derived entity's
  description. False keeps this operation LLM-free.
- **pending_pair_id** (<code>str | None</code>) – Client-verification pair to check and close in the
  match write transaction.
- **pending_check** (<code>Callable\[\[[GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)\], Awaitable[None]\] | None</code>) – Runs in that transaction under the match write lock,
  before the first write. It raises to abort the write.

**Returns:**

- <code>[RebuildResult](RebuildResult.md)</code> – The rebuilt resolved entities, the derived ids replaced, and the
- <code>[RebuildResult](RebuildResult.md)</code> – decisions the admission check refused.

**Raises:**

- <code>ValueError</code> – No decisions are supplied, a decision references a
  member outside the supplied component, or `pending_job_id` is
  set and `deferred` is None.
- <code>[GraphStoreFenceError](../../graphdb/errors/GraphStoreFenceError.md)</code> – The job no longer holds a live lease. Raised under
  every error policy.
- <code>[ResolvedEntityWriteError](ResolvedEntityWriteError.md)</code> – A job's matches were written but its
  resolved entity was not. The caller must fail the job.
