# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.0.12] - 2026-12-31

### Added

- Publish releases to the MCP Registry as `io.github.ontogr/agentic-graphrag`
- Add the plugin icon, listing metadata and PyPI classifiers

### Changed

- **Breaking:** Require chonkie 2 for chunking. The `Chunker` tokenizer is now a Hugging Face repository id, the default is `tokiers/o200k`, and stored documents are chunked again on their next add or update. See [Upgrade from 0.0.11](https://ontogr.github.io/agentic-graphrag/latest/guides/upgrade-from-0-0-11)

### Fixed

- Start the MCP server on new installs, which resolved to chonkie 2 and failed on import
- Report the package version in the MCP `serverInfo`
- Wait for a tokenizer download that another process holds instead of failing
- Reuse text splitters across headings of different lengths. Chunking a document with many headings no longer keeps up to 64 copies of the tokenizer in memory

## [0.0.11] - 2026-12-29

### Added

- Keep headings and tables in files added through MCP ([#250](https://github.com/ontogr/agentic-graphrag/pull/250))
- Expand the default schema and drop items outside it ([#251](https://github.com/ontogr/agentic-graphrag/pull/251))
- Raise evidence snippets to 1,200 characters ([#254](https://github.com/ontogr/agentic-graphrag/pull/254))
- Load Markdown front matter and MDX sources ([#255](https://github.com/ontogr/agentic-graphrag/pull/255))
- Report source lines and metadata with evidence ([#256](https://github.com/ontogr/agentic-graphrag/pull/256))
- Render checked drafts with numbered sources ([#257](https://github.com/ontogr/agentic-graphrag/pull/257))
- Prefix MCP tool names with agrag ([#258](https://github.com/ontogr/agentic-graphrag/pull/258))
- Flag decisions when a cited document's header values change ([#260](https://github.com/ontogr/agentic-graphrag/pull/260))
- Show passage staleness on decision supports ([#261](https://github.com/ontogr/agentic-graphrag/pull/261))
- Derive relationships from configured rules ([#262](https://github.com/ontogr/agentic-graphrag/pull/262))
- Extract relations that refer to the source document ([#264](https://github.com/ontogr/agentic-graphrag/pull/264))
- Derive relationships across matched entities ([#267](https://github.com/ontogr/agentic-graphrag/pull/267))
- Show matched entities as one in search and exploration ([#268](https://github.com/ontogr/agentic-graphrag/pull/268))
- Resolve similar entities with one question per entity ([#269](https://github.com/ontogr/agentic-graphrag/pull/269))
- Return whole passages and keep the words behind a relation ([#274](https://github.com/ontogr/agentic-graphrag/pull/274))
- Continue a passage search across page sizes ([#284](https://github.com/ontogr/agentic-graphrag/pull/284))
- Give each name in each passage its own entity ([#289](https://github.com/ontogr/agentic-graphrag/pull/289))
- Keep same-name people in one passage apart ([#290](https://github.com/ontogr/agentic-graphrag/pull/290))
- Ask a model which mentions of a name are one thing ([#291](https://github.com/ontogr/agentic-graphrag/pull/291))
- Let the server model answer name questions ([#292](https://github.com/ontogr/agentic-graphrag/pull/292))
- Read claims with their participants and source text ([#294](https://github.com/ontogr/agentic-graphrag/pull/294))
- Look up relationships within a document scope ([#295](https://github.com/ontogr/agentic-graphrag/pull/295))
- Search entities, relationships and claims without a passage hit ([#296](https://github.com/ontogr/agentic-graphrag/pull/296))
- Inspect records and tell entities of one name apart ([#299](https://github.com/ontogr/agentic-graphrag/pull/299))
- Expand graph records by one step in batches ([#300](https://github.com/ontogr/agentic-graphrag/pull/300))
- Open records by short ids in a scoped view ([#301](https://github.com/ontogr/agentic-graphrag/pull/301))
- List the records linked to an opened record ([#303](https://github.com/ontogr/agentic-graphrag/pull/303))
- Find the shortest chains of stated relationships ([#304](https://github.com/ontogr/agentic-graphrag/pull/304))
- Add grouped evidence search ([#309](https://github.com/ontogr/agentic-graphrag/pull/309))
- Improve work listing and outdated graph detection ([#311](https://github.com/ontogr/agentic-graphrag/pull/311))
- Keep claims in sync with document changes ([#313](https://github.com/ontogr/agentic-graphrag/pull/313))
- Add new MCP retrieval tools ([#314](https://github.com/ontogr/agentic-graphrag/pull/314))
- Improve link reporting and path search accuracy ([#315](https://github.com/ontogr/agentic-graphrag/pull/315))
- Store relationship embeddings and reuse stored vectors ([#319](https://github.com/ontogr/agentic-graphrag/pull/319))
- Add ingestion and memory profiles ([#320](https://github.com/ontogr/agentic-graphrag/pull/320))

### Changed

- Reuse Neo4j containers for ingestion tests and add a focused resolution command ([#275](https://github.com/ontogr/agentic-graphrag/pull/275))
- Batch the walk over all seeds of matched groups ([#287](https://github.com/ontogr/agentic-graphrag/pull/287))
- Simplify entity matching and core modules ([#307](https://github.com/ontogr/agentic-graphrag/pull/307))
- Consolidate MCP read tools ([#308](https://github.com/ontogr/agentic-graphrag/pull/308))
- Streamline entity embeddings ([#312](https://github.com/ontogr/agentic-graphrag/pull/312))
- Simplify evaluation with DeepEval ([#316](https://github.com/ontogr/agentic-graphrag/pull/316))
- Update the library agent to the new retrieval tools ([#317](https://github.com/ontogr/agentic-graphrag/pull/317))
- Simplify the relationship model ([#318](https://github.com/ontogr/agentic-graphrag/pull/318))

### Fixed

- Split text without breaks within the token budget ([#249](https://github.com/ontogr/agentic-graphrag/pull/249))
- Ground source document references in file names as well as titles ([#265](https://github.com/ontogr/agentic-graphrag/pull/265))
- Stop matching entities on embedding similarity alone ([#266](https://github.com/ontogr/agentic-graphrag/pull/266))
- Ask match questions after client extraction and updates ([#273](https://github.com/ontogr/agentic-graphrag/pull/273))
- Match the packaged client work skill to how results are checked ([#280](https://github.com/ontogr/agentic-graphrag/pull/280))
- Keep passage ranking stable across result limits and tied scores ([#282](https://github.com/ontogr/agentic-graphrag/pull/282))
- Distinguish unread hits from incomplete search coverage ([#283](https://github.com/ontogr/agentic-graphrag/pull/283))
- Read a matched group from every member in scope ([#286](https://github.com/ontogr/agentic-graphrag/pull/286))
- Read the position of a stored quote on every graph store ([#310](https://github.com/ontogr/agentic-graphrag/pull/310))
- Reject trailing newlines in identifiers and simplify filter_clause ([#297](https://github.com/ontogr/agentic-graphrag/pull/297))

## [0.0.10] - 2026-12-05

### Added

- Add Relate as the default graph store ([#217](https://github.com/ontogr/agentic-graphrag/pull/217))
- Default to client-side language model extraction and FastEmbed models ([#218](https://github.com/ontogr/agentic-graphrag/pull/218))
- Save documents chunk by chunk and resume interrupted runs ([#219](https://github.com/ontogr/agentic-graphrag/pull/219))
- Save valid client extraction results and return only invalid ones ([#220](https://github.com/ontogr/agentic-graphrag/pull/220))
- Add a project settings file and a locked model download ([#221](https://github.com/ontogr/agentic-graphrag/pull/221))
- Run one shared owner process per project graph ([#222](https://github.com/ontogr/agentic-graphrag/pull/222))
- Add the setup command and Codex and Claude Code plugins ([#223](https://github.com/ontogr/agentic-graphrag/pull/223))
- Prepare the shared owner model in the background ([#227](https://github.com/ontogr/agentic-graphrag/pull/227))
- Save waiting jobs and resume graph writes at readiness ([#228](https://github.com/ontogr/agentic-graphrag/pull/228))
- Drain graph owners during protocol upgrades ([#231](https://github.com/ontogr/agentic-graphrag/pull/231))
- Relay destructive confirmations through stdio ([#236](https://github.com/ontogr/agentic-graphrag/pull/236))
- Publish the default schema on the first add ([#239](https://github.com/ontogr/agentic-graphrag/pull/239))
- Return owner readiness and run progress in MCP replies ([#240](https://github.com/ontogr/agentic-graphrag/pull/240))

### Changed

- Import SciPy lazily for average-linkage clustering ([#234](https://github.com/ontogr/agentic-graphrag/pull/234))
- Import required BAML types directly ([#229](https://github.com/ontogr/agentic-graphrag/pull/229))
- Standardize naming and adopt ty 1.0 ([#244](https://github.com/ontogr/agentic-graphrag/pull/244))

### Fixed

- Use a 5 minute read timeout for the FalkorDB pool ([#216](https://github.com/ontogr/agentic-graphrag/pull/216))
- Apply project model settings and report setup progress ([#232](https://github.com/ontogr/agentic-graphrag/pull/232))
- Release a cutover lease when its holder has exited on this host ([#238](https://github.com/ontogr/agentic-graphrag/pull/238))
- Link adjacent chunks across incremental saves ([#245](https://github.com/ontogr/agentic-graphrag/pull/245))

## [0.0.9] - 2026-12-01

### Added

- Store graph schemas and ground evidence reads ([#195](https://github.com/ontogr/agentic-graphrag/pull/195))
- Ground model prompts in declared schema types ([#196](https://github.com/ontogr/agentic-graphrag/pull/196))
- Save proposed entity and relation types as candidates ([#197](https://github.com/ontogr/agentic-graphrag/pull/197))
- Review, rename and approve proposed types ([#198](https://github.com/ontogr/agentic-graphrag/pull/198))
- Keep rejected matches apart and check the embedding model ([#199](https://github.com/ontogr/agentic-graphrag/pull/199))
- Search and cite passages with their section headings ([#200](https://github.com/ontogr/agentic-graphrag/pull/200))
- Share decision and step rules and redact event sources ([#201](https://github.com/ontogr/agentic-graphrag/pull/201))
- Apply document scope to task history and decisions ([#202](https://github.com/ontogr/agentic-graphrag/pull/202))
- Confirm destructive MCP calls and register tools by default ([#203](https://github.com/ontogr/agentic-graphrag/pull/203))
- Record benchmark revisions and per-type extraction scores ([#204](https://github.com/ontogr/agentic-graphrag/pull/204))
- Record the decisions each run reads ([#205](https://github.com/ontogr/agentic-graphrag/pull/205))
- Add MCP workflow guides and a guide tool ([#206](https://github.com/ontogr/agentic-graphrag/pull/206))
- Set the schema and ingest documents through MCP ([#207](https://github.com/ontogr/agentic-graphrag/pull/207))
- Let MCP clients complete pending extraction work ([#209](https://github.com/ontogr/agentic-graphrag/pull/209))
- Let MCP clients verify matches, merge descriptions and write reports ([#208](https://github.com/ontogr/agentic-graphrag/pull/208))

### Fixed

- Flag decisions when a fetched but uncited source changes ([#191](https://github.com/ontogr/agentic-graphrag/pull/191))
- Honor configured LLM settings and match community reports by number ([#193](https://github.com/ontogr/agentic-graphrag/pull/193))

## [0.0.8] - 2026-11-19

### Changed

- Stream vector repair over sorted id pages ([#183](https://github.com/ontogr/agentic-graphrag/pull/183))

### Fixed

- Run blocking loader work off the event loop ([#181](https://github.com/ontogr/agentic-graphrag/pull/181))
- Resume and retry cutover commits instead of restarting them ([#182](https://github.com/ontogr/agentic-graphrag/pull/182))
- Fence pending writes by their cutover job ([#184](https://github.com/ontogr/agentic-graphrag/pull/184))
- Wait for a pending job before retrying a claimed entity name ([#185](https://github.com/ontogr/agentic-graphrag/pull/185))
- Use event-loop-safe locks for shared resources ([#186](https://github.com/ontogr/agentic-graphrag/pull/186))
- Skip LLM checks when provider access is unavailable ([#188](https://github.com/ontogr/agentic-graphrag/pull/188))
- Pass the request timeout to every BAML client and stabilize the live tests ([#189](https://github.com/ontogr/agentic-graphrag/pull/189))

## [0.0.7] - 2026-10-25

### Added

- Rank escalation by relation evidence and record relation provenance ([#166](https://github.com/ontogr/agentic-graphrag/pull/166))
- Add FalkorDB graph store ([#167](https://github.com/ontogr/agentic-graphrag/pull/167))
- Update vectorstore seam ([#170](https://github.com/ontogr/agentic-graphrag/pull/170))
- Update Qdrant vectorstore ([#171](https://github.com/ontogr/agentic-graphrag/pull/171))
- Update Milvus vectorstore ([#168](https://github.com/ontogr/agentic-graphrag/pull/168))
- Update Weaviate vectorstore ([#169](https://github.com/ontogr/agentic-graphrag/pull/169))

### Changed

- Use one set of names for tools, Python API and MCP settings ([#164](https://github.com/ontogr/agentic-graphrag/pull/164))
- Update context graph model and APIs ([#172](https://github.com/ontogr/agentic-graphrag/pull/172))
- Replace recipe retrieval with unified evidence tools ([#173](https://github.com/ontogr/agentic-graphrag/pull/173))

### Fixed

- Bound resolution concurrency and guard transitive merges ([#165](https://github.com/ontogr/agentic-graphrag/pull/165))
- Accept any discovery tool in the trajectory expected-tools rule ([#174](https://github.com/ontogr/agentic-graphrag/pull/174))
- Scope community detection to active schema ([#175](https://github.com/ontogr/agentic-graphrag/pull/175))

## [0.0.6] - 2026-10-19

### Added

- Record the content version on each chunk ([#131](https://github.com/ontogr/agentic-graphrag/pull/131))
- Update a document from an already built Document ([#133](https://github.com/ontogr/agentic-graphrag/pull/133))
- Record each document change and make add on an existing key an update ([#140](https://github.com/ontogr/agentic-graphrag/pull/140))
- Find, fetch and cite original source passages ([#138](https://github.com/ontogr/agentic-graphrag/pull/138))
- Add durable tasks with raw events and resumable steps ([#141](https://github.com/ontogr/agentic-graphrag/pull/141))
- Add a local MCP server with read tools for source evidence ([#143](https://github.com/ontogr/agentic-graphrag/pull/143))
- Navigate around a passage and find entities with their source support ([#144](https://github.com/ontogr/agentic-graphrag/pull/144))
- Add source status and graph index readiness ([#148](https://github.com/ontogr/agentic-graphrag/pull/148))
- Record evidence-linked decisions ([#147](https://github.com/ontogr/agentic-graphrag/pull/147))
- Add task and decision MCP tools ([#149](https://github.com/ontogr/agentic-graphrag/pull/149))
- Add task and event retention operations ([#151](https://github.com/ontogr/agentic-graphrag/pull/151))
- Review decisions after source changes and reaffirm them ([#152](https://github.com/ontogr/agentic-graphrag/pull/152))
- Record agent events and resume tasks ([#154](https://github.com/ontogr/agentic-graphrag/pull/154))
- Purge a document and its evidence after cutover ([#155](https://github.com/ontogr/agentic-graphrag/pull/155))
- Add provenance-aware connected memory and agent/MCP workflows ([#157](https://github.com/ontogr/agentic-graphrag/pull/157))
- Add readable source citations ([#159](https://github.com/ontogr/agentic-graphrag/pull/159))

### Changed

- Update the README, guides, reference pages, and documentation site ([#162](https://github.com/ontogr/agentic-graphrag/pull/162)).
- Remove generated Cypher retrieval ([#136](https://github.com/ontogr/agentic-graphrag/pull/136))
- Remove the separate Qdrant, Weaviate and Milvus backends and their extras. Vector search uses Neo4j's native indexes ([#139](https://github.com/ontogr/agentic-graphrag/pull/139)).
- Replace the agent workflow with a task-scoped agent that uses explicit document scope, project, agent and task identities ([#150](https://github.com/ontogr/agentic-graphrag/pull/150)).

### Fixed

- Make a document version's identity follow its text and structure ([#137](https://github.com/ontogr/agentic-graphrag/pull/137))
- Validate chunk content hashes ([#145](https://github.com/ontogr/agentic-graphrag/pull/145))
- Provision search indexes before running agent evaluations ([#156](https://github.com/ontogr/agentic-graphrag/pull/156))
- Read structured answers in answer and trajectory evaluations ([#158](https://github.com/ontogr/agentic-graphrag/pull/158))
- Resolve numbered citations in answer quality evaluation ([#160](https://github.com/ontogr/agentic-graphrag/pull/160))

## [0.0.5] - 2026-10-13

### Added

- Add the LegalBench-RAG benchmark ([#62](https://github.com/ontogr/agentic-graphrag/pull/62))
- Add the FinanceBench benchmark ([#67](https://github.com/ontogr/agentic-graphrag/pull/67))
- Add the GraphRAG-Bench benchmark ([#66](https://github.com/ontogr/agentic-graphrag/pull/66))
- Add the BEAM memory benchmark ([#64](https://github.com/ontogr/agentic-graphrag/pull/64))
- Shrink the Legal lite set to a quick check ([#69](https://github.com/ontogr/agentic-graphrag/pull/69))
- Add the HealthBench benchmark ([#65](https://github.com/ontogr/agentic-graphrag/pull/65))
- Use FastEmbed as the default dense embedder ([#80](https://github.com/ontogr/agentic-graphrag/pull/80))
- Store document hierarchy in the graph ([#81](https://github.com/ontogr/agentic-graphrag/pull/81))
- Add typed schema properties ([#88](https://github.com/ontogr/agentic-graphrag/pull/88))
- Add validated extraction settings and confidence levels ([#90](https://github.com/ontogr/agentic-graphrag/pull/90))
- Add schema hierarchy and relation rules ([#92](https://github.com/ontogr/agentic-graphrag/pull/92))
- Add a schema loader for dicts, label lists, JSON and YAML ([#95](https://github.com/ontogr/agentic-graphrag/pull/95))
- Add default schema and presets ([#97](https://github.com/ontogr/agentic-graphrag/pull/97))
- Export a schema as JSON Schema ([#98](https://github.com/ontogr/agentic-graphrag/pull/98))
- Export a schema as SHACL ([#100](https://github.com/ontogr/agentic-graphrag/pull/100))
- Import a schema from Pydantic classes ([#101](https://github.com/ontogr/agentic-graphrag/pull/101))
- Add JSON-LD schema export ([#102](https://github.com/ontogr/agentic-graphrag/pull/102))
- Import OWL schemas ([#103](https://github.com/ontogr/agentic-graphrag/pull/103))
- Add the candidate store and keep it out of every read path ([#104](https://github.com/ontogr/agentic-graphrag/pull/104))
- Load shipped schemas by name and accept any schema in Graph ([#105](https://github.com/ontogr/agentic-graphrag/pull/105))
- Store ancestor labels on entity nodes ([#107](https://github.com/ontogr/agentic-graphrag/pull/107))
- Read GLiNER output with confidence, parent labels and candidates ([#109](https://github.com/ontogr/agentic-graphrag/pull/109))
- Re-extract documents when the schema or settings change ([#114](https://github.com/ontogr/agentic-graphrag/pull/114))
- Escalate weak chunks to the LLM within a budget ([#116](https://github.com/ontogr/agentic-graphrag/pull/116))
- Ask the LLM for names and labels only and find spans in code ([#119](https://github.com/ontogr/agentic-graphrag/pull/119))
- Add document dates and refresh controls ([#121](https://github.com/ontogr/agentic-graphrag/pull/121))
- Capture extraction candidates ([#123](https://github.com/ontogr/agentic-graphrag/pull/123))
- Review and convert candidates ([#124](https://github.com/ontogr/agentic-graphrag/pull/124))

### Changed

- Remove unused merge chain lookups ([#70](https://github.com/ontogr/agentic-graphrag/pull/70))
- Add one module for loading entities by id ([#72](https://github.com/ontogr/agentic-graphrag/pull/72))
- Move pending state behind the stores ([#73](https://github.com/ontogr/agentic-graphrag/pull/73))
- Resolve mentions in one module ([#74](https://github.com/ontogr/agentic-graphrag/pull/74))
- Split Graph by lifecycle stage ([#75](https://github.com/ontogr/agentic-graphrag/pull/75))
- Use one failure rule for retrieval ([#76](https://github.com/ontogr/agentic-graphrag/pull/76))
- Shorten node identity and merge alias labels ([#86](https://github.com/ontogr/agentic-graphrag/pull/86))
- Rename structural edges to HAS_PART ([#87](https://github.com/ontogr/agentic-graphrag/pull/87))
- Index the pending tag for commit and rollback ([#110](https://github.com/ontogr/agentic-graphrag/pull/110))

### Fixed

- Replay job cleanup when resuming ([#71](https://github.com/ontogr/agentic-graphrag/pull/71))
- Protect credentials and settings loading ([#89](https://github.com/ontogr/agentic-graphrag/pull/89))
- Preserve undecided entity matches ([#91](https://github.com/ontogr/agentic-graphrag/pull/91))
- Retry graph transactions ([#93](https://github.com/ontogr/agentic-graphrag/pull/93))
- Reject schema names that collide with names the graph writes itself ([#96](https://github.com/ontogr/agentic-graphrag/pull/96))
- Protect committed jobs from rollback ([#99](https://github.com/ontogr/agentic-graphrag/pull/99))
- Guard match deactivation against pending edges ([#106](https://github.com/ontogr/agentic-graphrag/pull/106))
- Close gaps in the generated-Cypher gate ([#108](https://github.com/ontogr/agentic-graphrag/pull/108))
- Roll back an expired pending job before another job takes its document ([#111](https://github.com/ontogr/agentic-graphrag/pull/111))
- Validate the output of every extractor against the schema ([#112](https://github.com/ontogr/agentic-graphrag/pull/112))
- Defer job writes over committed rows to commit ([#113](https://github.com/ontogr/agentic-graphrag/pull/113))
- Keep concurrent jobs from losing a shared relation ([#115](https://github.com/ontogr/agentic-graphrag/pull/115))
- Resolve entities that concurrent adds create ([#117](https://github.com/ontogr/agentic-graphrag/pull/117))
- Write each document batch before extracting the next ([#118](https://github.com/ontogr/agentic-graphrag/pull/118))
- Cover the splitter in the chunker fingerprint ([#120](https://github.com/ontogr/agentic-graphrag/pull/120))
- Bound LLM requests and improve retries ([#122](https://github.com/ontogr/agentic-graphrag/pull/122))
- Cap selectolax below 1.0

## [0.0.4] - 2026-09-30

### Fixed

- Silence Neo4j warnings, stabilize imports and safety guards ([#59](https://github.com/ontogr/agentic-graphrag/pull/59))

## [0.0.3] - 2026-09-30

### Added

- Upgrade CI Milvus stack to v3.0 and pull MinIO from quay.io ([#12](https://github.com/ontogr/agentic-graphrag/pull/12))
- Add hierarchical community detection ([#13](https://github.com/ontogr/agentic-graphrag/pull/13))
- Isolate per-item failures in GraphStore bulk writes ([#18](https://github.com/ontogr/agentic-graphrag/pull/18))
- Track document identity and versioning in the graph ([#19](https://github.com/ontogr/agentic-graphrag/pull/19))
- Add candidate search and non-destructive entity resolution ([#25](https://github.com/ontogr/agentic-graphrag/pull/25))
- Add schema-aware research loop with flexible graph tools ([#26](https://github.com/ontogr/agentic-graphrag/pull/26))
- Resolve entity description conflicts via LLM ([#27](https://github.com/ontogr/agentic-graphrag/pull/27))
- Send neighbors and similarity to batched LLM verification ([#28](https://github.com/ontogr/agentic-graphrag/pull/28))
- Crash-safe graph mutation with non-destructive resolution ([#29](https://github.com/ontogr/agentic-graphrag/pull/29))
- Return the run ledger from agent `ainvoke` ([#33](https://github.com/ontogr/agentic-graphrag/pull/33))
- Add eval judge, median metric and CI evals ([#34](https://github.com/ontogr/agentic-graphrag/pull/34))
- Trace agent runs using OpenInference callback ([#35](https://github.com/ontogr/agentic-graphrag/pull/35))
- Add extraction quality evaluation ([#37](https://github.com/ontogr/agentic-graphrag/pull/37))
- Add answer quality evaluation ([#38](https://github.com/ontogr/agentic-graphrag/pull/38))
- Add entity resolution quality evaluation ([#39](https://github.com/ontogr/agentic-graphrag/pull/39))
- Add verifier calibration eval ([#40](https://github.com/ontogr/agentic-graphrag/pull/40))
- Per-sentence citation report and noise-tolerant answer gate ([#42](https://github.com/ontogr/agentic-graphrag/pull/42))
- Add agent trajectory evaluation ([#43](https://github.com/ontogr/agentic-graphrag/pull/43))
- Add per-document loader spans, retire traced decorator ([#44](https://github.com/ontogr/agentic-graphrag/pull/44))
- Trace the ingestion pipeline with OpenTelemetry spans ([#46](https://github.com/ontogr/agentic-graphrag/pull/46))
- Trace graph store, vector store and embedder with OpenTelemetry ([#47](https://github.com/ontogr/agentic-graphrag/pull/47))
- Trace every LLM call with per-request spans ([#48](https://github.com/ontogr/agentic-graphrag/pull/48))
- Add OpenTelemetry tracing to retrieval and agent tools ([#50](https://github.com/ontogr/agentic-graphrag/pull/50))
- Rework chunking with an explicit Chunker contract, rules and new strategies ([#51](https://github.com/ontogr/agentic-graphrag/pull/51))
- Add benchmark harness ([#57](https://github.com/ontogr/agentic-graphrag/pull/57))

### Changed

- Move StageFailure to common/data_models, fix loaders/ingestion cycle ([#45](https://github.com/ontogr/agentic-graphrag/pull/45))
- Move rule files into project skills ([#49](https://github.com/ontogr/agentic-graphrag/pull/49))

### Fixed

- Synthesize `SimpleAgent` answers with the LLM ([#30](https://github.com/ontogr/agentic-graphrag/pull/30))

## [0.0.2] - 2026-09-01

### Added

- Add .claude and expand AGENTS.md with agent rules ([#1](https://github.com/ontogr/agentic-graphrag/pull/1))
- Add ingestion layer with Graph.add and docling loaders ([#3](https://github.com/ontogr/agentic-graphrag/pull/3))
- Add entity extraction, resolution, and LLM clients ([#4](https://github.com/ontogr/agentic-graphrag/pull/4))
- Harden extraction and resolution against LLM edge cases ([#6](https://github.com/ontogr/agentic-graphrag/pull/6))
- Add embedder, vector store, and graph store backends ([#5](https://github.com/ontogr/agentic-graphrag/pull/5))
- Wire Graph.add pipeline with field-level merge and Graph.consolidate ([#7](https://github.com/ontogr/agentic-graphrag/pull/7))
- Add retrieval layer and agentic answering ([#8](https://github.com/ontogr/agentic-graphrag/pull/8))

## [0.0.1] - 2026-08-25

[unreleased]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.12..HEAD
[0.0.12]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.11..v0.0.12
[0.0.11]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.10..v0.0.11
[0.0.10]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.9..v0.0.10
[0.0.9]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.8..v0.0.9
[0.0.8]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.7..v0.0.8
[0.0.7]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.6..v0.0.7
[0.0.6]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.5..v0.0.6
[0.0.5]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.4..v0.0.5
[0.0.4]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.3..v0.0.4
[0.0.3]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.2..v0.0.3
[0.0.2]: https://github.com/ontogr/agentic-graphrag/compare/v0.0.1..v0.0.2
[0.0.1]: https://github.com/ontogr/agentic-graphrag/tree/v0.0.1

