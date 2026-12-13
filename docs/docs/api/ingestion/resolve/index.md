---
title: agrag.ingestion.resolve
sidebar_label: resolve
---

# `agrag.ingestion.resolve` \{#agrag-ingestion-resolve}

Entity resolution public API.

**Modules:**

- [**candidate_source**](candidate_source/index.md) – Candidate generation for in-batch and persisted graph entities.
- [**comparators**](comparators/index.md) – Comparison strategies used by entity resolution.
- [**exact_groups**](exact_groups/index.md) – Exact-name grouping for permanent raw entity records.
- [**resolution**](resolution/index.md) – Resolve mentions and persisted entities against the graph.
- [**resolver**](resolver/index.md) – Entity resolution: deciding which ExtractedEntity mentions are the same thing.
- [**shortlist**](shortlist/index.md) – Build the short list of similar entities that each question asks about.
- [**zone_classifier**](zone_classifier/index.md) – The name gate and thresholds of entity resolution.

**Classes:**

- [**BatchResolution**](resolution/BatchResolution.md) – The outcome of resolving one batch of mentions.
- [**CandidateSource**](candidate_source/CandidateSource.md) – Narrows which in-batch entity pairs resolution compares.
- [**Comparator**](comparators/Comparator.md) – One matching strategy a Resolver runs against a candidate pair.
- [**ComparisonResult**](comparators/ComparisonResult.md) – The verdict and evidence produced by one comparator.
- [**ComparisonVerdict**](comparators/ComparisonVerdict.md) – A Comparator's verdict on one entity pair.
- [**ExactMatch**](comparators/ExactMatch.md) – Matches when normalized text is identical. Never returns NO_MATCH.
- [**FuzzyMatch**](comparators/FuzzyMatch.md) – Fast-path accepter for near-identical names. Never returns NO_MATCH.
- [**GraphCandidateSource**](candidate_source/GraphCandidateSource.md) – Block by label in-batch. Search persisted entities globally with ANN.
- [**PersistedCandidateSource**](candidate_source/PersistedCandidateSource.md) – Supplies only candidate pairs between new mentions and raw graph entities.
- [**ResolutionGroup**](resolver/ResolutionGroup.md) – One set of ExtractedEntity indices resolution decided are the same entity.
- [**ResolutionResult**](resolver/ResolutionResult.md) – The groups and non-exact evidence of one pass.
- [**ResolvedMatch**](resolver/ResolvedMatch.md) – One confirmed non-exact match between two input entity indices.
- [**Resolver**](resolver/Resolver-ref.md) – Merges blocked candidate pairs whose names are equal or near-identical.

**Functions:**

- [**exact_resolution_groups**](exact_groups/exact_resolution_groups.md) – Group mentions only when they share exact raw-entity identity.
- [**find_exact_matches**](resolution/find_exact_matches.md) – Return each mention index's matching persisted Entity, if it has one.
- [**resolve_batch**](resolution/resolve_batch.md) – Resolve one extraction batch against itself and the persisted graph.

**Attributes:**

- [**BUILTIN_RELATION_TYPES**](resolution/BUILTIN_RELATION_TYPES.md) –
