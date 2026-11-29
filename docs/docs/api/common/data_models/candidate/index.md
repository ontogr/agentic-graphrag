---
title: agrag.common.data_models.candidate
sidebar_label: candidate
---

# `agrag.common.data_models.candidate` \{#agrag-common-data_models-candidate}

Candidate items rejected by the extraction schema.

**Classes:**

- [**CandidateRecord**](CandidateRecord.md) – One rejected extraction item, stored outside the entity graph.

**Functions:**

- [**candidate_key**](candidate_key.md) – Build a stable deduplication key for candidate content.
- [**is_proposable_label**](is_proposable_label.md) – Return whether a new type label can be saved as a candidate.
- [**normalize_candidate_text**](normalize_candidate_text.md) – Fold case, accents, punctuation and a leading English article.

**Attributes:**

- [**CANDIDATE_EDGE_TYPES**](CANDIDATE_EDGE_TYPES.md) –
- [**CANDIDATE_LABEL**](CANDIDATE_LABEL.md) –
- [**CandidateKind**](CandidateKind.md) –
- [**CandidateReason**](CandidateReason.md) –
- [**CandidateState**](CandidateState.md) –
- [**EVIDENCED_BY**](EVIDENCED_BY.md) –
- [**SOURCE**](SOURCE.md) –
- [**TARGET**](TARGET.md) –
