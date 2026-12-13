---
title: agrag.ingestion.resolve.resolver
sidebar_label: resolver
---

# `agrag.ingestion.resolve.resolver` \{#agrag-ingestion-resolve-resolver}

Entity resolution: deciding which ExtractedEntity mentions are the same thing.

**Classes:**

- [**Comparator**](Comparator.md) – One matching strategy a Resolver runs against a candidate pair.
- [**ComparisonResult**](ComparisonResult.md) – The verdict and evidence produced by one comparator.
- [**ComparisonVerdict**](ComparisonVerdict.md) – A Comparator's verdict on one entity pair.
- [**ExactMatch**](ExactMatch.md) – Matches when normalized text is identical. Never returns NO_MATCH.
- [**FuzzyMatch**](FuzzyMatch.md) – Fast-path accepter for near-identical names. Never returns NO_MATCH.
- [**ResolutionGroup**](ResolutionGroup.md) – One set of ExtractedEntity indices resolution decided are the same entity.
- [**ResolutionResult**](ResolutionResult.md) – The groups and non-exact evidence of one pass.
- [**ResolvedMatch**](ResolvedMatch.md) – One confirmed non-exact match between two input entity indices.
- [**Resolver**](Resolver-ref.md) – Merges blocked candidate pairs whose names are equal or near-identical.
