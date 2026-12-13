---
title: agrag.ingestion.resolve.resolver.Resolver
sidebar_label: Resolver
---

# `agrag.ingestion.resolve.resolver.Resolver` \{#agrag-ingestion-resolve-resolver-Resolver}

```python
Resolver(*, comparators:list[Comparator], candidate_source:CandidateSource, tracer:Tracer | None = None) -> None
```

Merges blocked candidate pairs whose names are equal or near-identical.

Exact identity groups mentions without evidence, and a near-identical fuzzy
score merges them with evidence. Every other pair stays apart.

**Functions:**

- [**resolve**](#agrag-ingestion-resolve-resolver-Resolver-resolve) – Resolve entity groups and retain each confirmed non-exact match.

**Attributes:**

- [**candidate_source**](#agrag-ingestion-resolve-resolver-Resolver-candidate_source) –
- [**comparators**](#agrag-ingestion-resolve-resolver-Resolver-comparators) –

**Parameters:**

- **comparators** (<code>list\[[Comparator](Comparator.md)\]</code>) – The ExactMatch and FuzzyMatch tiers, each picked out
  by type. A missing one falls back to its defaults.
- **candidate_source** (<code>[CandidateSource](../candidate_source/CandidateSource.md)</code>) – Narrows which pairs get compared at all.
- **tracer** (<code>Tracer | None</code>) – Opens this resolver's spans.

## `candidate_source` \{#agrag-ingestion-resolve-resolver-Resolver-candidate_source}

```python
candidate_source = candidate_source
```

## `comparators` \{#agrag-ingestion-resolve-resolver-Resolver-comparators}

```python
comparators = comparators
```

## `resolve` \{#agrag-ingestion-resolve-resolver-Resolver-resolve}

```python
resolve(entities:list[ExtractedEntity], *, similarity_by_pair:dict[tuple[int, int], float] | None = None, chunk_ids_by_index:dict[int, set[UUID]] | None = None, already_decided_pairs:set[tuple[int, int]] | None = None, blocked_pairs:set[tuple[int, int]] | None = None) -> ResolutionResult
```

Resolve entity groups and retain each confirmed non-exact match.

**Parameters:**

- **entities** (<code>list\[[ExtractedEntity](../../../common/data_models/extraction/ExtractedEntity.md)\]</code>) – The entities to resolve. Only entities passed in the
  same call are ever compared against each other — resolving
  against previously-resolved entities from an earlier call is
  not supported by this Resolver.
- **similarity_by_pair** (<code>dict\[tuple\[int, int\], float\] | None</code>) – Already-known similarity scores keyed by
  `(min(left, right), max(left, right))`, such as an ANN
  backend's hit score. Recorded on matches. Not mutated.
- **chunk_ids_by_index** (<code>dict\[int, set\[UUID\]\] | None</code>) – Actual source chunks per mention or persisted entity.
  Omitted entries mean unknown; None uses mention chunk ids.
- **already_decided_pairs** (<code>set\[tuple\[int, int\]\] | None</code>) – Previously joined pairs to count, not skip.
- **blocked_pairs** (<code>set\[tuple\[int, int\]\] | None</code>) – Pairs with a keep apart block, never merged.

**Returns:**

- <code>[ResolutionResult](ResolutionResult.md)</code> – Groups and evidence.
