---
title: agrag.evidence
sidebar_position: 12
---


# `agrag.evidence` \{#agrag-evidence}

Evidence search, exact fetch, navigation, entity search and citation checks.

The functions take a graph store and enforce the caller's document scope inside
their queries. Evidence ids name passage text of one version of a document.

**Modules:**

- [**citation**](citation/index.md) – Check that cited evidence ids trace to evidence the caller fetched.
- [**claims**](claims/index.md) – Read claims with their participants and the sources of their sentences.
- [**contract**](contract/index.md) – Shared tool contract for the evidence reader, MCP tools and agent tools.
- [**cursors**](cursors/index.md) – Continue a search or a list from where an earlier page of it ended.
- [**delivered**](delivered/index.md) – Record what a reader reply delivers, for the caller that keeps the record.
- [**delivery**](delivery/index.md) – Deliver an answer as text in parts that a caller can continue.
- [**discovery**](discovery/index.md) – Find entities, relations, claims and passages for one question, independently.
- [**entities**](entities/index.md) – Find entities by name or meaning, and explore typed relations around one entity.
- [**expand**](expand/index.md) – Read the immediate connections of entities, relations, claims and passages.
- [**fetch**](fetch/index.md) – Fetch the exact text behind evidence ids, limited to the caller's scope.
- [**grouped**](grouped/index.md) – Search the four kinds of record at once and return one list of rows for each kind.
- [**guide**](guide/index.md) – The retrieval guide and the schema text that a view of the graph shows.
- [**ids**](ids/index.md) – Encode and decode evidence ids.
- [**inspection**](inspection/index.md) – Read what the graph holds about one entity, relation or claim.
- [**links**](links/index.md) – List the links of known records by handle, one row for each linked record.
- [**navigate**](navigate/index.md) – Navigate from one evidence passage to its neighbors, within scope and bounds.
- [**paths**](paths/index.md) – Find the shortest chains of stated relations between two entities.
- [**reader**](reader/index.md) – Read the five retrieval operations from one view of the graph.
- [**record_text**](record_text/index.md) – Write stored records and original text as short rows or in full, for a model.
- [**records**](records/index.md) – Open records and list their links by handle, and deliver the answer in parts.
- [**render**](render/index.md) – Render validated evidence citations without changing their fetched provenance.
- [**rerank**](rerank/index.md) – Cross-encoder reranker for fused evidence hits.
- [**run_status**](run_status/index.md) – Reads the document runs that replies and document listings report.
- [**search**](search/index.md) – Find visible passages by full-text search, vector search, or both.
- [**source_status**](source_status/index.md) – Read the committed lifecycle and index state of a document source.
- [**themes**](themes/index.md) – Find themes: entity communities with the passages that mention their members.
- [**view**](view/index.md) – Keep one caller's view of the graph, and the short ids of what it has shown.

**Classes:**

- [**CrossEncoderReranker**](rerank/CrossEncoderReranker.md) – A reranker backed by a FastEmbed cross-encoder.
- [**EvidenceReader**](reader/EvidenceReader.md) – Answer retrieval calls from one view of the graph.
- [**EvidenceView**](view/EvidenceView.md) – One caller's view. `open_view` makes it, and only the host may hold it.
- [**GraphReadError**](reader/GraphReadError.md) – A call that failed because the graph could not be read.
- [**PageReply**](reader/PageReply.md) – A reply that lists records, with the view that its ids belong to.
- [**ReadError**](reader/ReadError.md) – A call that the reader cannot answer. The message says what to do.
- [**SearchCursorError**](cursors/SearchCursorError.md) – A cursor that cannot continue the search or list it was passed to.
- [**SearchReply**](reader/SearchReply.md) – The groups of a search, with the view that their ids belong to.
- [**ViewChangedError**](view/ViewChangedError.md) – The view cannot be used for this call. Open a new one.

**Functions:**

- [**check_citations**](citation/check_citations.md) – Return one verdict for each cited evidence id, in the order given.
- [**check_view**](view/check_view.md) – Check that a view is the one a caller means and still shows the present state.
- [**discover**](discovery/discover.md) – Run the requested routes for one question and return each result separately.
- [**entity_search**](entities/entity_search.md) – Find up to `limit` entities that match a query by name or by meaning.
- [**expand_many**](expand/expand_many.md) – Return what `expand` returns for each record, with shared reads.
- [**explore_relationships**](entities/explore_relationships.md) – Explore the entity relations around one entity, within bounds.
- [**fetch_evidence**](fetch/fetch_evidence.md) – Return the whole text of each evidence id, in the order given.
- [**find_paths**](paths/find_paths.md) – Return the shortest chains of stated relations between two entities.
- [**find_relations**](discovery/find_relations.md) – Return the stated relations that fit the given parts. Nothing is ranked.
- [**inspect_claim**](inspection/inspect_claim.md) – Return one claim, and the requested categories about it.
- [**inspect_entity**](inspection/inspect_entity.md) – Return the identity of one entity, and the requested categories about it.
- [**inspect_relationship**](inspection/inspect_relationship.md) – Return one stated relation, and the requested categories about it.
- [**keep_delivered_text**](delivered/keep_delivered_text.md) – Read the original text that an open call delivered and keep its outcomes.
- [**list_connections**](links/list_connections.md) – Return one row for each record that the graph links to each given record.
- [**navigate_document_tree**](navigate/navigate_document_tree.md) – Return the passages that one relation reaches from an evidence id.
- [**open_records**](records/open_records.md) – Return the full stored record or the original text behind each handle.
- [**open_view**](view/open_view.md) – Open a view of the graph for one caller.
- [**record_rows**](record_text/record_rows.md) – Return one row for each record, and give each of them a handle.
- [**render_citations**](render/render_citations.md) – Replace validated inline IDs with numbered citations and a source list.
- [**search_evidence**](search/search_evidence.md) – Find up to `limit` visible passages that match a query.
- [**search_records**](grouped/search_records.md) – Return rows of entities, relationships, claims and passages for one question.
- [**search_themes**](themes/search_themes.md) – Find up to `limit` themes whose member passages match a query.
- [**shown_document_keys**](delivered/shown_document_keys.md) – Return the keys of the documents that a reply shows.

**Attributes:**

- [**ConnectionKind**](contract/ConnectionKind.md) –
- [**Reranker**](rerank/Reranker.md) –
- [**SearchTarget**](contract/SearchTarget.md) –
- [**SourceWindow**](contract/SourceWindow.md) –
