---
title: agrag.ingestion.resolve
sidebar_label: resolve
---

# `agrag.ingestion.resolve` \{#agrag-ingestion-resolve}

Entity resolution public API.

**Modules:**

- [**candidate_source**](candidate_source/index.md) – Candidate generation for in-batch and persisted graph entities.
- [**exact_groups**](exact_groups/index.md) – Exact-name grouping for permanent raw entity records.
- [**resolution**](resolution/index.md) – Find the persisted raw entity of each mention, and group mentions by it.
- [**resolver**](resolver/index.md) – Result models for one entity resolution pass.
- [**shortlist**](shortlist/index.md) – Build the short list of similar entities that each question asks about.
- [**zone_classifier**](zone_classifier/index.md) – The name gate and thresholds of entity resolution.

**Classes:**

- [**BatchResolution**](resolution/BatchResolution.md) – The outcome of resolving one batch of mentions.
- [**CandidateSource**](candidate_source/CandidateSource.md) – Narrows which in-batch entity pairs resolution compares.
- [**GraphCandidateSource**](candidate_source/GraphCandidateSource.md) – Block by label in-batch. Search persisted entities globally with ANN.
- [**ResolutionGroup**](resolver/ResolutionGroup.md) – One set of ExtractedEntity indices resolution decided are the same entity.
- [**ResolutionResult**](resolver/ResolutionResult.md) – The groups and non-exact evidence of one pass.
- [**ResolvedMatch**](resolver/ResolvedMatch.md) – One confirmed non-exact match between two input entity indices.

**Functions:**

- [**exact_resolution_groups**](exact_groups/exact_resolution_groups.md) – Group mentions that share one raw entity.
- [**find_exact_matches**](resolution/find_exact_matches.md) – Return each mention index's matching persisted Entity, if it has one.
- [**resolve_batch**](resolution/resolve_batch.md) – Find the persisted raw entity of each mention in one extraction batch.

**Attributes:**

- [**BUILTIN_RELATION_TYPES**](resolution/BUILTIN_RELATION_TYPES.md) –
