---
title: agrag.ingestion.graph.Graph
sidebar_label: Graph
---

# `agrag.ingestion.graph.Graph` \{#agrag-ingestion-graph-Graph}

```python
Graph(*, schema:SchemaSource, graph_store:GraphStore, embedder:Embedder, vector_store:VectorStore | None = None, extractor:Extractor | None = None, tracer:Tracer | None = None, cutover_settings:CutoverJobSettings | None = None, extraction_settings:ExtractionSettings | None = None, llm_extractor:LLMExtractor | None = None, chunker:Chunker | None = None, embed_heading_path:bool = True, max_llm_pairs:int = MAX_LLM_PAIRS, llm_concurrency:int = DEFAULT_LLM_CONCURRENCY) -> None
```

A knowledge graph that a caller can open and add content to.

A graph writes under the schema it was opened with. Pause writers before
replacing a schema and reopen their graph handles against the new schema.
A write whose fingerprint check detects a replacement raises
`StaleSchemaError`. A write already past that check may still finish.

**Functions:**

- [**add**](#agrag-ingestion-graph-Graph-add) – Add content to the graph.
- [**apply_patch**](#agrag-ingestion-graph-Graph-apply_patch) – Publish an additive schema patch and convert its approved candidates.
- [**cancel_document_run**](#agrag-ingestion-graph-Graph-cancel_document_run) – Pause the running run of one document and keep the chunks it saved.
- [**close**](#agrag-ingestion-graph-Graph-close) – Release the graph store. Close any external vector store separately.
- [**consolidate**](#agrag-ingestion-graph-Graph-consolidate) – Run non-destructive resolution against every persisted raw entity.
- [**convert_candidates**](#agrag-ingestion-graph-Graph-convert_candidates) – Turn approved candidates into graph data after applying their patch.
- [**deactivate_match**](#agrag-ingestion-graph-Graph-deactivate_match) – Deactivate a match, keep its pair apart, and rebuild resolved entities.
- [**delete_document**](#agrag-ingestion-graph-Graph-delete_document) – Soft-delete a document by closing its current HAS_PART edges.
- [**detect_communities**](#agrag-ingestion-graph-Graph-detect_communities) – Detect entity communities via hierarchical Leiden.
- [**document_run_status**](#agrag-ingestion-graph-Graph-document_run_status) – Return the status of the run that saves one document, or None.
- [**lift_keep_apart**](#agrag-ingestion-graph-Graph-lift_keep_apart) – Lift the keep apart block on a pair.
- [**list_documents**](#agrag-ingestion-graph-Graph-list_documents) – List one current-version summary per stored document.
- [**list_match_blocks**](#agrag-ingestion-graph-Graph-list_match_blocks) – Return committed keep apart blocks in creation-time order.
- [**list_matches**](#agrag-ingestion-graph-Graph-list_matches) – Return committed match records in decided-time order.
- [**list_pending_work**](#agrag-ingestion-graph-Graph-list_pending_work) – Return one page of pending work for a client model to perform.
- [**open**](#agrag-ingestion-graph-Graph-open) – Open a graph, connecting and fully provisioning graph_store.
- [**purge_document**](#agrag-ingestion-graph-Graph-purge_document) – Hard-delete every stored version of a document and its evidence.
- [**reevaluate**](#agrag-ingestion-graph-Graph-reevaluate) – Reevaluate matches among the given entities.
- [**repair_vectors**](#agrag-ingestion-graph-Graph-repair_vectors) – Re-embed missing committed vectors and optionally prune absent nodes.
- [**resume_document_runs**](#agrag-ingestion-graph-Graph-resume_document_runs) – Continue the saved runs of unfinished documents.
- [**source_status**](#agrag-ingestion-graph-Graph-source_status) – Read a source's version, job lease and search index state.
- [**submit_work_results**](#agrag-ingestion-graph-Graph-submit_work_results) – Validate and apply client results for pending work.
- [**update**](#agrag-ingestion-graph-Graph-update) – Replace one document version, or re-extract it in place.

**Attributes:**

- [**chunker**](#agrag-ingestion-graph-Graph-chunker) (<code>[Chunker](../../chunking/chunker/Chunker-ref.md)</code>) – The chunker that splits every document.
- [**effective_mode**](#agrag-ingestion-graph-Graph-effective_mode) (<code>Literal['gliner', 'hybrid', 'llm', 'client']</code>) – The extraction mode this graph uses.
- [**extraction_settings**](#agrag-ingestion-graph-Graph-extraction_settings) –
- [**llm_extractor**](#agrag-ingestion-graph-Graph-llm_extractor) (<code>[LLMExtractor](../extract/LLMExtractor.md) | None</code>) – The LLM slot, whether injected or built from environment settings.
- [**llm_identity**](#agrag-ingestion-graph-Graph-llm_identity) (<code>str | None</code>) – Comma-joined client models, or the extractor class name, or None.

**Parameters:**

- **schema** (<code>[SchemaSource](../../schema/loader/SchemaSource.md)</code>) – The schema the extractor receives. A `GraphSchema` is
  used as given. Any other value goes through `load_schema`: a
  `Preset`, a shipped name (`"default"`, `"operations"` or
  `"legal"`), a file path, a dict, a list of strings, a Pydantic
  class, or JSON text. Raises `SchemaLoadError` when the
  value is not a valid schema.
- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where entities, relations, chunks, and MENTIONED_IN
  edges are written.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Populates entity embeddings for native vector search.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Exclusive external vector index. None uses graph indexes.
- **extractor** (<code>[Extractor](../extract/Extractor.md) | None</code>) – The local extraction slot, used in `gliner` and
  `hybrid` modes.
- **tracer** (<code>Tracer | None</code>) – A tracer to record spans for every step. Pass None for none.
- **cutover_settings** (<code>[CutoverJobSettings](../settings/CutoverJobSettings.md) | None</code>) – Lease configuration for the Cutover Jobs
  add/update/delete_document run through. None uses
  CutoverJobSettings defaults.
- **extraction_settings** (<code>[ExtractionSettings](../settings/ExtractionSettings.md) | None</code>) – The extraction settings this graph uses.
  None uses settings from a GLiNER extractor, or
  the ExtractionSettings defaults. Pass the same object to both.
- **llm_extractor** (<code>[LLMExtractor](../extract/LLMExtractor.md) | None</code>) – The LLM slot used in `hybrid` and `llm` modes.
  None builds a BAMLExtractor when LLM settings are configured.
- **chunker** (<code>[Chunker](../../chunking/chunker/Chunker-ref.md) | None</code>) – The chunker that splits every document. None uses
  `Chunker()`.
- **embed_heading_path** (<code>bool</code>) – Whether chunk embeddings include the chunk's
  heading path above its text. The stored text does not change.
  Existing embeddings stay until a document is re-chunked with
  `update()`.
- **max_llm_pairs** (<code>int</code>) – The most ambiguous entity pairs that resolution sends
  to the LLM for each label. A lower value bounds the number of
  verification calls and leaves more pairs undecided. Zero sends
  no pairs to the LLM.
- **llm_concurrency** (<code>int</code>) – Maximum concurrent LLM verification requests per
  resolution call. Concurrent operations have separate limits.

**Raises:**

- <code>ValueError</code> – `llm_concurrency` is less than one.

## `add` \{#agrag-ingestion-graph-Graph-add}

```python
add(sources:SourcesType | None = None, *, text:str | None = None, documents:Sequence[Document] | None = None, loader:Loader | None = None, error_policy:ErrorPolicy = ErrorPolicy.RAISE, on_progress:Callable[[AddResult], None] | None = None, return_chunks:bool = False, read_options:ReadOptions | None = None) -> AddResult
```

Add content to the graph.

Give exactly one of `sources`, `text`, and `documents`.

A key that already has a current version is handled as `update`
handles it. Content that matches the stored version is skipped and
counted in `ingestion.unchanged`, and changed content replaces the
current version. A key without a current
version, such as a new key or a deleted document, is added as a new
document. Calling `add` again with the same documents therefore writes
only what changed.

If an extraction fails for a chunk, the document and its chunks are
written without the extraction stamp, so the next `update` extracts
them again instead of returning a no-op.

Two calls that run at the same time can each create an entity with the
same name. The document that claims the name second waits until the
other document's write finishes, then is written again. If that write
committed, the document merges onto the entity it created. If it rolled
back, the document writes the entity itself. Each conflicting document
waits at most five minutes, so a batch can wait longer in total. If the
name is still claimed after that, the document is not written. A job whose
lease has expired no longer counts as pending, so the wait ends early. Its
tagged rows stay until `Graph.open` recovers the job. A document that
changed while it waited is not retried. Under `RAISE` the call
raises `GraphStoreAliasConflictError`. Under `SKIP` and
`QUARANTINE` the call continues, and the document is reported in
`AddResult.storage.failures`.

**Parameters:**

- **sources** (<code>SourcesType | None</code>) – A file path, a directory, a glob, or a list of these.
- **text** (<code>str | None</code>) – Raw text to add as one document.
- **documents** (<code>Sequence\[[Document](../../common/data_models/document/Document-ref.md)\] | None</code>) – Already-built documents to add directly.
- **loader** (<code>[Loader](../../loaders/base/Loader.md) | None</code>) – A loader to use instead of the registry default. It requires
  a single-file `sources`. A directory, glob, or list of sources
  raises an error.
- **error_policy** (<code>[ErrorPolicy](../../loaders/types/ErrorPolicy.md)</code>) – The action to take on a per-source error.
- **on_progress** (<code>Callable\[\[[AddResult](../reports/add_result/AddResult.md)\], None\] | None</code>) – A callback the call runs after each batch and once more
  at the end with the fully-populated result. During entity
  resolution it also receives progress snapshots with resolver
  batch counts and elapsed time. A document that is retried after
  an alias conflict reports its progress again from the start.
- **return_chunks** (<code>bool</code>) – Whether to include the produced chunks in the
  returned AddResult. False by default to avoid holding full text
  for a large corpus when not needed. Chunks of a document that
  is updated instead of added are not included.
- **read_options** (<code>[ReadOptions](../../loaders/types/ReadOptions.md) | None</code>) – How loaders read sources, including the normalization of
  decoded text. None uses `ReadOptions()` defaults.

**Returns:**

- <code>[AddResult](../reports/add_result/AddResult.md)</code> – A summary of what was added per pipeline stage. Resolution runs
  automatically: exact identity plus fuzzy, embedding, and
  capped LLM zones over one combined mention list, with
  confirmed matches persisted as MATCHES edges and derived
  ResolvedEntity nodes. LLM verification calls stay bounded
  at ceil(L * MAX_LLM_PAIRS / 10) requests for L labels;
  within each label, the highest-similarity pairs are verified
  first. Inspect result.resolution.ambiguous_count for uncertain
  model verdicts. `failed_llm_requests` counts requests that
  raised, `cap_truncated_pairs` counts ambiguous pairs over
  the per-label cap, and `llm_unavailable_pairs` counts
  ambiguous pairs skipped because LLM settings or a comparator
  were unavailable.
  These pairs stay undecided. `in_batch_groups` counts only
  groups with at least two mentions from this batch.
  `escalation` counts the chunks the LLM extractor read in this
  call. The call logs that report at INFO when an LLM extractor
  is set.

**Raises:**

- <code>ValueError</code> – The call got zero, or more than one, of `sources`, `text`,
  and `documents`. Also raised when `loader` is set without
  `sources`, or with a source that can match more than one file.
- <code>UnsupportedFormatError</code> – No loader is registered for a source's format.
- <code>MissingExtraError</code> – A loader is registered for a source's format, but its
  package extra is not installed. This error follows `error_policy`
  instead of always stopping the call.
- <code>ValueError</code> – The input contains multiple documents with the same
  `document_key`.
- <code>GraphStoreAliasConflictError</code> – Under `RAISE`, a name this call
  created still belonged to another entity after the wait.
- <code>Exception</code> – A commit failure other than an alias conflict propagates
  regardless of `error_policy`. Documents committed earlier in this
  call remain committed.

## `apply_patch` \{#agrag-ingestion-graph-Graph-apply_patch}

```python
apply_patch(patch:SchemaPatch | Path, *, version:str | None = None, export_to:Path | None = None, overwrite:bool = False, error_policy:ErrorPolicy = ErrorPolicy.RAISE) -> ApplyReport
```

Publish an additive schema patch and convert its approved candidates.

A retry against the already published schema resumes conversion or
export without advancing the version.

**Parameters:**

- **patch** (<code>[SchemaPatch](../../common/data_models/candidate_review/SchemaPatch.md) | Path</code>) – The approved schema patch or its JSON file.
- **version** (<code>str | None</code>) – New schema version. None increments a numeric version.
- **export_to** (<code>Path | None</code>) – Optional destination for the applied YAML schema.
- **overwrite** (<code>bool</code>) – Whether to replace an existing export.
- **error_policy** (<code>[ErrorPolicy](../../loaders/types/ErrorPolicy.md)</code>) – How to handle post-commit vector and embedding failures.

**Returns:**

- <code>[ApplyReport](../reports/conversion_report/ApplyReport.md)</code> – The schema version, publication state, conversion, and export path.

**Raises:**

- <code>ValueError</code> – The patch has a different base or needs an explicit version.
- <code>[StaleSchemaError](../../schema/errors/StaleSchemaError.md)</code> – The stored schema has changed since this graph opened.
- <code>OSError</code> – The export destination is invalid or could not be written.

## `cancel_document_run` \{#agrag-ingestion-graph-Graph-cancel_document_run}

```python
cancel_document_run(document_key:str) -> DocumentRunStatus | None
```

Pause the running run of one document and keep the chunks it saved.

A paused run is not resumed when the graph opens. Call
`resume_document_runs` with the key to continue it, or
`delete_document` to discard it.

**Returns:**

- <code>[DocumentRunStatus](../../common/data_models/document_run/DocumentRunStatus.md) | None</code> – The run's status after the call, or None when the key has no run.
- <code>[DocumentRunStatus](../../common/data_models/document_run/DocumentRunStatus.md) | None</code> – A run that is not running keeps its state.

## `chunker` \{#agrag-ingestion-graph-Graph-chunker}

```python
chunker: Chunker
```

The chunker that splits every document.

## `close` \{#agrag-ingestion-graph-Graph-close}

```python
close() -> None
```

Release the graph store. Close any external vector store separately.

## `consolidate` \{#agrag-ingestion-graph-Graph-consolidate}

```python
consolidate(*, apply:bool = False) -> ConsolidationReport
```

Run non-destructive resolution against every persisted raw entity.

Dry-run by default: produces matches before any node is touched. Pass
apply=True to write MATCHES edges and derived ResolvedEntity nodes.

For each EntityType label in self.\_schema, fetches every persisted
entity with that label, bounds the pairs actually compared with
GraphCandidateSource's ANN-backed persisted_candidate_indices, and
runs the same zone-routed resolution add() uses (exact, fuzzy
fast-path, embedding similarity, capped LLM review) over those
candidate pairs. Confirmed non-exact matches preserve both raw
Entity nodes and their relationships.

LLM verification calls stay bounded: at most
ceil(L * MAX_LLM_PAIRS / 10) requests for L labels, as in Graph.add.
Within a label, the highest-similarity pairs are verified first.

**Parameters:**

- **apply** (<code>bool</code>) – Write the confirmed matches and rebuild resolved entities.
  False produces a report only.

A failed read of an entity's candidates does not stop the pass. That
entity is not compared in this call and the report lists the failure.

**Returns:**

- <code>[ConsolidationReport](../reports/consolidation_report/ConsolidationReport.md)</code> – A report of every confirmed non-exact match, applied or not,
  plus the count of uncertain LLM verdicts, failed LLM requests,
  pairs over the per-label cap, pairs skipped because LLM
  settings were missing, and every other failure.

## `convert_candidates` \{#agrag-ingestion-graph-Graph-convert_candidates}

```python
convert_candidates(patch:SchemaPatch | Path, *, error_policy:ErrorPolicy = ErrorPolicy.RAISE) -> ConversionReport
```

Turn approved candidates into graph data after applying their patch.

The graph must use the updated schema. Entity candidates become entity
nodes in place or fold into an exact-name owner. Relation and property
candidates become graph data. Graph writes are atomic; repeated calls
skip candidates already converted.

**Parameters:**

- **patch** (<code>[SchemaPatch](../../common/data_models/candidate_review/SchemaPatch.md) | Path</code>) – The schema patch, or its JSON file path.
- **error_policy** (<code>[ErrorPolicy](../../loaders/types/ErrorPolicy.md)</code>) – How to report description embedding failures that
  occur after the graph transaction commits.

**Returns:**

- <code>[ConversionReport](../reports/conversion_report/ConversionReport.md)</code> – Counts of converted data and reasons for skipped candidates.

**Raises:**

- <code>[PatchNotAppliedError](../../candidates/errors/PatchNotAppliedError.md)</code> – The active schema does not include the patch.

## `deactivate_match` \{#agrag-ingestion-graph-Graph-deactivate_match}

```python
deactivate_match(match_id:UUID) -> list[ResolvedEntity]
```

Deactivate a match, keep its pair apart, and rebuild resolved entities.

The pair stays apart until :meth:`lift_keep_apart` lifts its block.

**Raises:**

- <code>ValueError</code> – The match does not exist or an in-flight job has not
  committed it.

## `delete_document` \{#agrag-ingestion-graph-Graph-delete_document}

```python
delete_document(document_key:str) -> UpdateResult
```

Soft-delete a document by closing its current HAS_PART edges.

Currency is read transitively through `HAS_PART`: closing the
open edges removes the document from retrieval while its chunks,
the `Document` node, and contributed entities stay in the graph
for provenance. An unknown `document_key` is a no-op. Entities
mentioned only by this document's chunks lose their last evidence
and are pruned with their shrunken clusters. The close and the
prune run as one job's commit and cleanup, so a crash either
leaves the document untouched or completes the deletion.

**Parameters:**

- **document_key** (<code>str</code>) – The stable key of the document to delete.

**Returns:**

- <code>[UpdateResult](../reports/update_result/UpdateResult.md)</code> – The deletion summary: `no_op=True` when nothing was stored
  under the key, otherwise `parts_closed` with
  `new_content_hash=None` and no `add_result`.

<details open>
<summary>Note</summary>

The close-only degenerate case of `Graph.update()`. Both
call into the same shared document-lifecycle helpers. See
`Graph.add()` for the shared ingestion behavior.

</details>

## `detect_communities` \{#agrag-ingestion-graph-Graph-detect_communities}

```python
detect_communities(*, apply:bool = False, max_cluster_size:int = 10, resolution:float = 1.0, seed:int | None = 3735928559) -> CommunityDetectionReport
```

Detect entity communities via hierarchical Leiden.

Dry-run by default. It produces a report of the communities that the
call will write before any node is touched. Pass apply=True to write
them.

Uses relationships declared in this graph's schema between nodes with
declared entity labels, then runs hierarchical Leiden off the event
loop. Stored relationships outside the schema do not affect clustering.
Every prior run's Community nodes and MEMBER_OF edges are deleted before
the new ones are written when apply=True. This is a full recompute, not
an incremental update, so there is no notion of merging this run's
output with a previous one.

**Parameters:**

- **apply** (<code>bool</code>) – Write the computed communities. False produces a report only.
- **max_cluster_size** (<code>int</code>) – Forwarded to compute_communities.
- **resolution** (<code>float</code>) – Forwarded to compute_communities.
- **seed** (<code>int | None</code>) – Forwarded to compute_communities.

**Returns:**

- <code>[CommunityDetectionReport](../reports/community_detection_report/CommunityDetectionReport.md)</code> – A report of every community this call found, applied or not.

**Raises:**

- <code>[CommunityDetectionMissingExtraError](../community/CommunityDetectionMissingExtraError.md)</code> –
  graspologic-native is not installed.

## `document_run_status` \{#agrag-ingestion-graph-Graph-document_run_status}

```python
document_run_status(document_key:str) -> DocumentRunStatus | None
```

Return the status of the run that saves one document, or None.

A complete run is reported too. None means the key has never had a run,
or its run was discarded by `delete_document` or `purge_document`.

## `effective_mode` \{#agrag-ingestion-graph-Graph-effective_mode}

```python
effective_mode: Literal['gliner', 'hybrid', 'llm', 'client']
```

The extraction mode this graph uses.

## `extraction_settings` \{#agrag-ingestion-graph-Graph-extraction_settings}

```python
extraction_settings = settings
```

## `lift_keep_apart` \{#agrag-ingestion-graph-Graph-lift_keep_apart}

```python
lift_keep_apart(entity_a_id:UUID, entity_b_id:UUID) -> None
```

Lift the keep apart block on a pair.

Nothing is rebuilt here. The pair can match again in a later add,
consolidation, or re-evaluation.

**Parameters:**

- **entity_a_id** (<code>UUID</code>) – One endpoint of the pair.
- **entity_b_id** (<code>UUID</code>) – The other endpoint.

## `list_documents` \{#agrag-ingestion-graph-Graph-list_documents}

```python
list_documents() -> list[DocumentSummary]
```

List one current-version summary per stored document.

A document whose run is unfinished carries that run's status in `run`.

## `list_match_blocks` \{#agrag-ingestion-graph-Graph-list_match_blocks}

```python
list_match_blocks(*, limit:int = 100, after_key:tuple[str, str] | None = None) -> list[MatchBlock]
```

Return committed keep apart blocks in creation-time order.

**Parameters:**

- **limit** (<code>int</code>) – Maximum rows, between 1 and 500. Defaults to 100.
- **after_key** (<code>tuple\[str, str\] | None</code>) – Keyset cursor `(created_at, id)` from a previous page.

**Returns:**

- <code>list\[[MatchBlock](../../common/data_models/resolved_entity/MatchBlock.md)\]</code> – The keep apart blocks, in ascending creation-time and id order.

## `list_matches` \{#agrag-ingestion-graph-Graph-list_matches}

```python
list_matches(*, entity_id:UUID | None = None, limit:int = 100, after_key:tuple[str, str] | None = None) -> list[MatchRecord]
```

Return committed match records in decided-time order.

**Parameters:**

- **entity_id** (<code>UUID | None</code>) – When set, only matches touching this entity are read.
- **limit** (<code>int</code>) – Maximum rows, between 1 and 500. Defaults to 100.
- **after_key** (<code>tuple\[str, str\] | None</code>) – Keyset cursor `(decided_at, id)` from a previous page.

**Returns:**

- <code>list\[[MatchRecord](../../common/data_models/resolved_entity/MatchRecord.md)\]</code> – The match records, in ascending decided-time and id order.

## `list_pending_work` \{#agrag-ingestion-graph-Graph-list_pending_work}

```python
list_pending_work(kind:PendingWorkKind, *, limit:int) -> PendingWorkBatch
```

Return one page of pending work for a client model to perform.

Each item carries an id, a content version and the untrusted source
text. The batch also carries the model instructions, the output schema
and the graph types the result may name.

**Parameters:**

- **kind** (<code>[PendingWorkKind](../../common/data_models/client_work/PendingWorkKind.md)</code>) – The kind of work to list.
- **limit** (<code>int</code>) – The largest number of items to return.

**Returns:**

- <code>[PendingWorkBatch](../../common/data_models/client_work/PendingWorkBatch.md)</code> – The batch and how many items remain after it.

## `llm_extractor` \{#agrag-ingestion-graph-Graph-llm_extractor}

```python
llm_extractor: LLMExtractor | None
```

The LLM slot, whether injected or built from environment settings.

## `llm_identity` \{#agrag-ingestion-graph-Graph-llm_identity}

```python
llm_identity: str | None
```

Comma-joined client models, or the extractor class name, or None.

None when the LLM slot is unset.

## `open` \{#agrag-ingestion-graph-Graph-open}

```python
open(*, schema:SchemaSource, graph_store:GraphStore | GraphStoreName = DEFAULT_GRAPH_STORE, embedder:Embedder | None = None, vector_store:VectorStore | None = None, extractor:Extractor | None = None, tracer:Tracer | None = None, cutover_settings:CutoverJobSettings | None = None, extraction_settings:ExtractionSettings | None = None, llm_extractor:LLMExtractor | None = None, chunker:Chunker | None = None, embed_heading_path:bool = True, max_llm_pairs:int = MAX_LLM_PAIRS, llm_concurrency:int = DEFAULT_LLM_CONCURRENCY, replace_schema:bool = False, require_no_stored_schema:bool = False, expected_fingerprint:str | None = None, close_stores_on_error:bool = True) -> Graph
```

Open a graph, connecting and fully provisioning graph_store.

Provisioning order: connect, then register every label/relation type
this graph will ever write (schema's own labels/types plus the fixed
system names CHUNK_LABEL/BUILTIN_RELATION_TYPES), then
setup_constraints(), then setup_indexes(), then vector and full-text
indexes for every schema entity label, then the full-text index on chunk
text. A brand-new database is fully ready,
including the merge_key uniqueness constraints the global exact-match
tier relies on, the embedding vector indexes native search needs, the
entity name indexes that entity search reads, and the chunk full-text
index that evidence search reads, before this call returns. The
`StoredSchema` label is registered before constraints are set up, so
its id is unique and only one schema record can be published. Once the
stores are ready, it publishes the schema against the fingerprint it
observed, so a writer that started from an obsolete schema is refused.

**Parameters:**

- **schema** (<code>[SchemaSource](../../schema/loader/SchemaSource.md)</code>) – The schema the extractor receives. A `GraphSchema` is
  used as given. Any other value goes through `load_schema`: a
  `Preset`, a shipped name (`"default"`, `"operations"` or
  `"legal"`), a file path, a dict, a list of strings, a Pydantic
  class, or JSON text. Raises `SchemaLoadError` when the
  value is not a valid schema.
- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md) | [GraphStoreName](../../graphdb/GraphStoreName.md)</code>) – Store instance or backend name. The default opens a
  Relate graph in the project graph directory. Call `close()`
  to release the store when the graph is no longer needed.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md) | None</code>) – Populates embeddings for vector search. None builds a
  FastEmbed embedder with the project file's `[embedding]` settings
  for a Relate store, or with session settings for other stores.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Exclusive external vector index. None uses graph indexes.
- **extractor** (<code>[Extractor](../extract/Extractor.md) | None</code>) – The local extraction slot, used in `gliner` and
  `hybrid` modes.
- **tracer** (<code>Tracer | None</code>) – A tracer to record spans for every step. Pass None for none.
- **cutover_settings** (<code>[CutoverJobSettings](../settings/CutoverJobSettings.md) | None</code>) – Lease configuration for the Cutover Jobs
  add/update/delete_document run through. None uses
  CutoverJobSettings defaults.
- **extraction_settings** (<code>[ExtractionSettings](../settings/ExtractionSettings.md) | None</code>) – Extraction settings for this graph; see
  __init__. Fields it sets win over the project settings file. When
  it is None, the file's `[extraction]` values apply to the
  default settings. The file applies only when no `extractor` is
  passed. Raises `ProjectSettingsConflictError` when an
  environment value differs from the file.
- **llm_extractor** (<code>[LLMExtractor](../extract/LLMExtractor.md) | None</code>) – The LLM slot; see __init__.
- **chunker** (<code>[Chunker](../../chunking/chunker/Chunker-ref.md) | None</code>) – The chunker that splits every document; see __init__.
- **embed_heading_path** (<code>bool</code>) – Whether chunk embeddings include the heading path;
  see __init__.
- **max_llm_pairs** (<code>int</code>) – The most ambiguous entity pairs sent to the LLM for each
  label during resolution; see __init__.
- **llm_concurrency** (<code>int</code>) – Maximum concurrent LLM verification requests per
  resolution call. Concurrent operations have separate limits.
- **replace_schema** (<code>bool</code>) – Accept changes that remove or tighten the stored
  schema. False raises `SchemaChangeError` for such changes.
- **require_no_stored_schema** (<code>bool</code>) – Require that no schema is stored both
  when the open starts and when it publishes. True makes a
  first-only publication fail if another writer published first.
- **expected_fingerprint** (<code>str | None</code>) – The fingerprint of the stored schema that the
  caller approved. The open fails when the store holds another
  schema, and publication commits only while the store still holds
  this one. None uses the schema the open observes.
- **close_stores_on_error** (<code>bool</code>) – Close the graph store, and the vector store
  when present, if provisioning fails. Set False when the caller
  shares those stores with active readers. A store built by
  this call is always closed on error.

**Returns:**

- <code>Graph</code> – A graph connected to graph_store and ready to accept add() calls.

**Raises:**

- <code>ValueError</code> – `llm_concurrency` is less than one.
- <code>ProjectSettingsConflictError</code> – An environment value disagrees with the
  project settings file. Nothing is opened.
- <code>[SchemaChangeError](../../schema/errors/SchemaChangeError.md)</code> – The change removes or tightens the stored schema
  and `replace_schema` is false.
- <code>EmbeddingDimensionMismatchError</code> – A vector index in graph_store
  already exists with a different dimension than the embedder
  produces.
- <code>VectorPlacementError</code> – The graph records a different embedding model
  or probe, or holds content with no placement record.
- <code>[StaleSchemaError](../../schema/errors/StaleSchemaError.md)</code> – `require_no_stored_schema` is true but a schema
  is stored, or the stored schema is not
  `expected_fingerprint` when the open starts or publishes.
- <code>Exception</code> – Whatever connect(), registration, constraint/index
  setup, or vector-index provisioning raises. The stores are
  closed first unless `close_stores_on_error` is false.

## `purge_document` \{#agrag-ingestion-graph-Graph-purge_document}

```python
purge_document(document_key:str) -> UpdateResult
```

Hard-delete every stored version of a document and its evidence.

The commit removes the chunk, section, table and figure nodes of every
version. Each relation that cites those chunks in `source_chunk_ids`
drops them, and a relation left with no evidence is deleted, whether or
not a chunk still mentions its endpoints. Pending candidates that cite
the chunks are deleted too. Entities that lose their last evidence, the
ones mentioned by the chunks and the endpoints of the relations they
cited, are pruned after the commit, as for a delete. The Document node
and its activation records stay, and each dependent decision is flagged
`source_removed`. Purging a key that has no stored content is a no-op.

This lives on `Graph` rather than `HistoryRetention`: a purge needs
the graph schema, embedder and cutover settings to clean up, and
`HistoryRetention` covers only project-scoped conversation history.

Approved and rejected candidates remain without their removed evidence
links. Community summaries remain until community detection runs again.
Purge scans relationships for chunk citations and deletes content in one
transaction. Preflight rejects more than 10,000 content nodes, cited
relations, pending candidates, or combined mention and citation endpoint
records before starting the cutover job.

**Parameters:**

- **document_key** (<code>str</code>) – The stable key of the document to purge.

**Returns:**

- <code>[UpdateResult](../reports/update_result/UpdateResult.md)</code> – The purge summary: `no_op=True` when no content was stored under the
  key, otherwise `parts_closed` with `new_content_hash=None`
  and no `add_result`.

**Raises:**

- <code>ValueError</code> – The document exceeds a purge preflight record limit.

## `reevaluate` \{#agrag-ingestion-graph-Graph-reevaluate}

```python
reevaluate(entity_ids:list[UUID]) -> ReevaluationReport
```

Reevaluate matches among the given entities.

Fetches exactly the supplied entities, compares same-label pairs
only among this set through one zone-routed Resolver pass, writes
confirmed matches that lack an active edge, and deactivates active
edges only when the resolver rejects their pair. Exact-text pairs
never gain or lose edges. An active edge is deactivated only when the
resolver rejects its pair: an embedding score under the discard
threshold, or an explicit LLM "no match". When the resolver cannot
decide the pair (the LLM request failed, the pair was over the
per-label cap, no LLM settings were found, or the model answered
uncertain), the edge stays active and its id appears in
`matches_unverified`. Nothing outside the input set is compared or
touched, and nothing calls this automatically.

LLM verification calls stay bounded at ceil(L * MAX_LLM_PAIRS / 10)
requests for L labels, as in Graph.add. Within a label, the
highest-similarity pairs are verified first.

**Parameters:**

- **entity_ids** (<code>list\[UUID\]</code>) – The persisted entities to reevaluate, deduped with
  input order preserved.

**Returns:**

- <code>[ReevaluationReport](../reports/reevaluation_report/ReevaluationReport.md)</code> – Which entities were reevaluated, which matches were added,
  which match edges were deactivated, which were left
  unverified, how many inputs had no incident added or removed
  edge, and the counts of failed LLM requests, pairs over the
  per-label cap, and pairs skipped because LLM settings were
  missing.

**Raises:**

- <code>ValueError</code> – An id has no live persisted entity.

## `repair_vectors` \{#agrag-ingestion-graph-Graph-repair_vectors}

```python
repair_vectors(kinds:Sequence[VectorKind] | None = None, *, prune:bool = False) -> VectorRepairResult
```

Re-embed missing committed vectors and optionally prune absent nodes.

**Parameters:**

- **kinds** (<code>Sequence\[[VectorKind](../../common/data_models/vector_record/VectorKind.md)\] | None</code>) – Collections to repair. None repairs all four kinds.
- **prune** (<code>bool</code>) – Delete store ids whose nodes no longer exist in the graph.

**Returns:**

- <code>[VectorRepairResult](../../common/data_models/vector_record/VectorRepairResult.md)</code> – Checked, missing, upserted and pruned counts and failures per kind.

**Raises:**

- <code>ValueError</code> – The graph uses graph-native vector indexes.

## `resume_document_runs` \{#agrag-ingestion-graph-Graph-resume_document_runs}

```python
resume_document_runs(*, document_key:str | None = None) -> list[DocumentRunStatus]
```

Continue the saved runs of unfinished documents.

`Graph.open` calls this with no key, which resumes every running run.
Pass a key to resume that document's run even when it is paused or
failed. A resumed run starts its attempts again.

**Parameters:**

- **document_key** (<code>str | None</code>) – The key of one run to resume, or None for every
  running run.

**Returns:**

- <code>list\[[DocumentRunStatus](../../common/data_models/document_run/DocumentRunStatus.md)\]</code> – The status of each run that was resumed.

## `source_status` \{#agrag-ingestion-graph-Graph-source_status}

```python
source_status(document_key:str) -> SourceStatus
```

Read a source's version, job lease and search index state.

## `submit_work_results` \{#agrag-ingestion-graph-Graph-submit_work_results}

```python
submit_work_results(kind:PendingWorkKind, results:Sequence[WorkResult]) -> SubmitOutcome
```

Validate and apply client results for pending work.

Extraction results are judged one by one. Each valid result is applied
separately, and each invalid result is returned in `errors` with its
reason. Conflicting results for one item id refuse that item only. A
result that becomes stale can be refused after earlier results are saved.
An identical repeat changes nothing. Enrichment results are checked as a
batch, so one invalid output refuses every result. Check `accepted`
and `errors` and resubmit refused items.

**Parameters:**

- **kind** (<code>[PendingWorkKind](../../common/data_models/client_work/PendingWorkKind.md)</code>) – The kind of work being submitted.
- **results** (<code>Sequence\[[WorkResult](../../common/data_models/client_work/WorkResult.md)\]</code>) – The results to validate and apply.

**Returns:**

- <code>[SubmitOutcome](../../common/data_models/client_work/SubmitOutcome.md)</code> – The number of applied results and one error per refused result.

## `update` \{#agrag-ingestion-graph-Graph-update}

```python
update(document_key:str, *, text:str | None = None, sources:SourcesType | None = None, document:Document | None = None, loader:Loader | None = None, error_policy:ErrorPolicy = ErrorPolicy.RAISE, read_options:ReadOptions | None = None, force:bool = False) -> UpdateResult
```

Replace one document version, or re-extract it in place.

Looks up the persisted `Document` node by `document_key`. The update
is a no-op, returning before any chunking, extraction, or writes, only
when the document has an open chunk and the content hash, the chunker
fingerprint, the schema fingerprint, the extraction fingerprint and dates
all equal the stored ones, and `force` is false.
If only the extraction fingerprint differs (a
description, a threshold, or the model name), the document is extracted
again in place. Its chunks stay and are not embedded again. The old
evidence of the document is removed at the commit, and entities that
only the old run produced are removed. If the content, the chunker, or
the schema structure differs, the new version is written. The old
version closes at the commit, and entities that only the old version
produced are removed. If an extraction fails for a chunk, the document is
not stamped current, so the next update extracts it again. An in-place
update keeps the previous evidence of the failed chunk. Chunks written
before the fingerprints were recorded are extracted in place when their
content, chunker, and schema match. A document closed by
`delete_document` has no open chunk, so the same text is added again.
If only `published_at` or `content_date` differs, the two dates are
written and nothing is extracted.

The new version ingests under a Cutover Job holding this document's
lease. The commit flips the job, closes the document's open
`HAS_PART` edges, and clears every pending tag in one transaction, so
a crash either leaves the old version untouched or completes the
replacement including cleanup. Entities that lose their last evidence
are pruned after the commit, so replacement mentions count as evidence.
A source must resolve to exactly one document.

An update and another call that run at the same time can each create an
entity with the same name. The update waits until the other document's
write finishes, then is written again. If that write committed, the
update merges onto the entity it created. If it rolled back, the update
writes the entity itself. The wait lasts at most five minutes. If the name
is still claimed after that, the update is not written and the committed
version stays in place. A job whose lease has expired no longer counts as
pending, so the wait ends early. Its tagged rows stay until `Graph.open`
recovers the job. An update does not retry if the document changed while it
waited.
Under `RAISE` the call raises `GraphStoreAliasConflictError`. Under
`SKIP` and `QUARANTINE` it returns an `UpdateResult` with
`new_content_hash` set to `None` and the failure in
`add_result.storage.failures`.

**Parameters:**

- **document_key** (<code>str</code>) – The stable key of the document to replace.
- **text** (<code>str | None</code>) – Replacement text. Give exactly one of `text`, `sources`, and
  `document`.
- **sources** (<code>SourcesType | None</code>) – A single-file source, glob, or path list resolving to
  exactly one document.
- **document** (<code>[Document](../../common/data_models/document/Document-ref.md) | None</code>) – An already-built replacement Document. It skips loading and
  normalization, so its text and `content_hash` are used as given.
  Its `resolved_document_key` must equal `document_key`.
- **loader** (<code>[Loader](../../loaders/base/Loader.md) | None</code>) – A loader override for a single-file `sources`.
- **error_policy** (<code>[ErrorPolicy](../../loaders/types/ErrorPolicy.md)</code>) – RAISE propagates a stage failure. Any other
  policy records it and continues. A same-name conflict that
  outlasts the wait is recorded under the same rule. Candidate
  storage failures always abort replacement to preserve committed
  evidence.
- **read_options** (<code>[ReadOptions](../../loaders/types/ReadOptions.md) | None</code>) – How loaders read the replacement, including the
  normalization of its text. None uses `ReadOptions()` defaults.
- **force** (<code>bool</code>) – Extract the entities again on the same chunks, even when the
  stored values match. Has no effect when the text, the chunker or
  the schema changed, because those already write a new version.

**Returns:**

- <code>[UpdateResult](../reports/update_result/UpdateResult.md)</code> – The update summary. A no-op reports `no_op=True` with no
  `add_result`. A metadata-only update also has no `add_result`
  and reports `parts_closed=0`. The `decision` identifies the
  selected update path. An extraction reports `parts_closed` plus the
  fresh ingestion's `add_result`. An unknown `document_key`
  ingests fresh with `previous_content_hash=None` and
  `parts_closed=0`.

**Raises:**

- <code>ValueError</code> – Other than exactly one of `text`, `sources`, and
  `document` is given, a loader override targets multiple sources, a
  source resolves to any number of documents other than one, or the
  `document` key differs from `document_key`.
- <code>GraphStoreAliasConflictError</code> – Under `RAISE`, a name this update
  created still belonged to another entity after the wait.
- <code>Exception</code> – A commit failure other than an alias conflict propagates
  regardless of `error_policy`. Documents committed earlier in this
  call remain committed.

<details open>
<summary>Note</summary>

The fresh-content path shares `ingest_chunks()` with
`Graph.add()`; both callers observe the same pipeline behavior
for the same input.

</details>
