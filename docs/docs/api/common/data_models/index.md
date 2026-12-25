---
title: agrag.common.data_models
sidebar_label: data_models
---

# `agrag.common.data_models` \{#agrag-common-data_models}

Shared data models used by agrag components.

**Modules:**

- [**agent_answer**](agent_answer/index.md) – Structured final answer produced by the default evidence agent.
- [**chunk**](chunk/index.md) – The Chunk model: one retrieval-sized piece of a Document.
- [**claim**](claim/index.md) – Claims stored in the graph: statements a chunk makes about its entities.
- [**client_enrichment**](client_enrichment/index.md) – Models shared by the client match and report work kinds.
- [**client_work**](client_work/index.md) – Models for LLM work an MCP client performs on the graph's behalf.
- [**community**](community/index.md) – The Community model: a Leiden-detected entity cluster with an LLM report.
- [**cutover_job**](cutover_job/index.md) – Names and lifecycle states of the Cutover Job node.
- [**data_point**](data_point/index.md) – The base class for a graph node.
- [**decision**](decision/index.md) – Models for decision records: choices, their evidence supports and reads.
- [**default_schema**](default_schema/index.md) – The default schema: fourteen entity types and twenty-one typed relations.
- [**derived_facts**](derived_facts/index.md) – Models for deterministic derived relationship rules and their proofs.
- [**discovery**](discovery/index.md) – Models for discovery of entities, relations, claims and passages.
- [**document**](document/index.md) – The Document model: one unit of source text, before chunking.
- [**document_run**](document_run/index.md) – Names, states and status of the run that saves one document chunk by chunk.
- [**dropped**](dropped/index.md) – Counts of items discarded during extraction or merge.
- [**entity**](entity/index.md) – A permanent graph node for one name in one passage.
- [**entity_group**](entity_group/index.md) – The matched entities that stand for one thing, and the name they are shown by.
- [**entity_search**](entity_search/index.md) – Models for entity search and bounded entity exploration.
- [**evidence**](evidence/index.md) – Models for evidence references, search results, fetch outcomes and citations.
- [**expansion**](expansion/index.md) – Models for the immediate connections of one entity, relation, claim or passage.
- [**extraction**](extraction/index.md) – Pre-resolution entity, relation and claim mentions produced by an Extractor.
- [**extraction_reply**](extraction_reply/index.md) – The typed reply one extraction call can return.
- [**graph_record**](graph_record/index.md) – Graph storage record shapes for GraphStore.
- [**graph_schema**](graph_schema/index.md) – The GraphSchema contract: entity and relation types extraction validates against.
- [**index_record**](index_record/index.md) – Index descriptions that a graph store reports to retrieval and ingestion.
- [**inspection**](inspection/index.md) – Models for inspecting one entity, relation or claim.
- [**match_question**](match_question/index.md) – Questions that ask which similar entities are the same thing as one entity.
- [**mcp_job**](mcp_job/index.md) – Models for long-running MCP operations.
- [**mcp_waiting_work**](mcp_waiting_work/index.md) – Inputs saved while an MCP job waits for the embedding model.
- [**navigation**](navigation/index.md) – Models for bounded navigation around one evidence passage.
- [**normalization**](normalization/index.md) – The Normalization model: how a loader turned source bytes into text.
- [**owner_readiness**](owner_readiness/index.md) – Readiness of a shared graph owner.
- [**presets**](presets/index.md) – Preset schema fragments that add entity types to a base schema.
- [**provenance**](provenance/index.md) – Provenance types for a chunk.
- [**record_view**](record_view/index.md) – Models for reading records by the short ids that one view of the graph gives out.
- [**relation**](relation/index.md) – The canonical, deduped graph relationship that merge mechanics produces.
- [**resolved_entity**](resolved_entity/index.md) – Identity clusters for non-destructive entity resolution.
- [**retention**](retention/index.md) – Models for project-scoped event redaction and task deletion.
- [**scope**](scope/index.md) – Document scope grammar shared by the evidence and history reads.
- [**search_result**](search_result/index.md) – One retrieved item, tagged with source and relevance score.
- [**stage_failure**](stage_failure/index.md) – Per-stage failure record and its per-call cap.
- [**structure**](structure/index.md) – Stable keys, node ids, reading order and ancestry for the sections of a Document.
- [**task**](task/index.md) – Models for durable task state: tasks, raw events, steps and resume views.
- [**theme_search**](theme_search/index.md) – Models for theme search over detected communities.
- [**update_decision**](update_decision/index.md) – Outcomes for updating a stored document.
- [**vector_record**](vector_record/index.md) – Vector index types shared by the graph store and retrieval.
- [**write_result**](write_result/index.md) – Error codes and the base result of task and decision trace writes.

**Classes:**

- [**Cardinality**](graph_schema/Cardinality.md) – Declared limits on distinct endpoints of one relation, across its patterns.
- [**Chunk**](chunk/Chunk-ref.md) – One retrieval-sized piece of a Document.
- [**CollectionInfo**](vector_record/CollectionInfo.md) – The dimensions, distance metric and record count of a collection.
- [**Community**](community/Community-ref.md) – A cluster of entities detected by hierarchical Leiden, with an LLM report.
- [**DerivedFact**](derived_facts/DerivedFact.md) – A relationship inferred from source relationship premises.
- [**DerivedRule**](derived_facts/DerivedRule.md) – A transitive or supersession rule loaded from YAML.
- [**DerivedRuleCount**](derived_facts/DerivedRuleCount.md) – Counts of derived edges and skipped cycle entities for one rule.
- [**Distance**](vector_record/Distance.md) – A distance metric a vector index compares embeddings with.
- [**Document**](document/Document-ref.md) – One unit of source text, before chunking.
- [**DocumentFamily**](document/DocumentFamily.md) – The shape of a document's source.
- [**DocumentSection**](document/DocumentSection.md) – One heading of a document and the content directly under it.
- [**Entity**](entity/Entity-ref.md) – A permanent graph node for one name in one passage, never destroyed.
- [**EntityType**](graph_schema/EntityType.md) – One kind of entity a schema recognizes.
- [**GraphSchema**](graph_schema/GraphSchema.md) – A versioned contract of entity and relation types.
- [**HeaderChange**](decision/HeaderChange.md) – One source header value before and after a metadata-only re-ingest.
- [**NodeRecord**](graph_record/NodeRecord.md) – One graph node, ready to write.
- [**Normalization**](normalization/Normalization-ref.md) – How a loader turned source bytes into `Document.text`.
- [**PageProvenance**](provenance/PageProvenance.md) – The location of a chunk across one or more pages.
- [**Preset**](presets/Preset.md) – A curated set of entity types to add to a base schema.
- [**PropertySpec**](graph_schema/PropertySpec.md) – The declaration of one property on an entity type.
- [**Relation**](relation/Relation-ref.md) – A resolved relationship between two Entity nodes.
- [**RelationPremise**](derived_facts/RelationPremise.md) – A step used to prove a derived fact.
- [**RelationRecord**](graph_record/RelationRecord.md) – One graph relationship, ready to write.
- [**RelationType**](graph_schema/RelationType.md) – One kind of relation a schema recognizes.
- [**ResolvedEntity**](resolved_entity/ResolvedEntity.md) – A cluster of entities that refer to the same thing.
- [**SearchResult**](search_result/SearchResult.md) – One retrieved item, tagged with where it came from.
- [**SourceFormat**](document/SourceFormat.md) – A source format that a loader can read.
- [**SourceHeaderChanges**](decision/SourceHeaderChanges.md) – The source header values that changed during re-ingestion.
- [**SourceName**](document/SourceName.md) – The source of a passage, as identified by the document loader.
- [**TextProvenance**](provenance/TextProvenance.md) – The location of a chunk inside flattened document text.
- [**Unit**](document/Unit.md) – One piece of content in a section, such as a paragraph or a table.
- [**UnitKind**](document/UnitKind.md) – The kind of content in a unit.
- [**VectorKind**](vector_record/VectorKind.md) – Collections for chunks, claims, raw entities, resolved entities and communities.
- [**VectorRecord**](vector_record/VectorRecord.md) – An embedding with searchable labels and its exact embedding input.
- [**VectorRepairCounts**](vector_record/VectorRepairCounts.md) – Repair counts and failures for one collection.
- [**VectorRepairResult**](vector_record/VectorRepairResult.md) – Repair outcomes keyed by collection kind.
- [**VectorTarget**](vector_record/VectorTarget.md) – A graph node whose external vector needs synchronization.

**Attributes:**

- [**DEFAULT_SCHEMA**](default_schema/DEFAULT_SCHEMA-ref.md) –
- [**LEGAL**](presets/LEGAL.md) – Legal types: contracts and regulations.
- [**OPERATIONS**](presets/OPERATIONS.md) – Operations types: facilities, services and occupations.
