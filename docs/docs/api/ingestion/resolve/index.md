---
title: agrag.ingestion.resolve
sidebar_label: resolve
---

# `agrag.ingestion.resolve` \{#agrag-ingestion-resolve}

Entity resolution public API.

**Modules:**

- [**candidate_source**](candidate_source/index.md) – Candidate search over the persisted graph entities.
- [**exact_groups**](exact_groups/index.md) – Exact-name grouping for permanent raw entity records.
- [**resolution**](resolution/index.md) – Find the persisted raw entity of each mention, and group mentions by it.
- [**shortlist**](shortlist/index.md) – Build the short list of similar entities that each question asks about.
- [**zone_classifier**](zone_classifier/index.md) – The name gate and thresholds of entity resolution.

**Classes:**

- [**BatchResolution**](resolution/BatchResolution.md) – The outcome of resolving one batch of mentions.
- [**GraphCandidateSource**](candidate_source/GraphCandidateSource.md) – Search persisted entities globally with ANN over the configured indexes.
- [**ResolutionGroup**](exact_groups/ResolutionGroup.md) – One set of ExtractedEntity indices that are the same entity.

**Functions:**

- [**exact_resolution_groups**](exact_groups/exact_resolution_groups.md) – Group mentions that share one raw entity.
- [**find_exact_matches**](resolution/find_exact_matches.md) – Return each mention index's matching persisted Entity, if it has one.
- [**resolve_batch**](resolution/resolve_batch.md) – Find the persisted raw entity of each mention in one extraction batch.

**Attributes:**

- [**BUILTIN_RELATION_TYPES**](resolution/BUILTIN_RELATION_TYPES.md) –
