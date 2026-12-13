---
title: agrag.ingestion.resolve.candidate_source
sidebar_label: candidate_source
---

# `agrag.ingestion.resolve.candidate_source` \{#agrag-ingestion-resolve-candidate_source}

Candidate generation for in-batch and persisted graph entities.

**Classes:**

- [**CandidateSource**](CandidateSource.md) – Narrows which in-batch entity pairs resolution compares.
- [**GraphCandidateSource**](GraphCandidateSource.md) – Block by label in-batch. Search persisted entities globally with ANN.
- [**PersistedCandidateSource**](PersistedCandidateSource.md) – Supplies only candidate pairs between new mentions and raw graph entities.

**Functions:**

- [**read_candidates**](read_candidates.md) – Read the persisted candidates for one mention, or report the failure.
