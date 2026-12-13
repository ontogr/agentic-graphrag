---
title: agrag.ingestion.resolve.comparators.FuzzyMatch
sidebar_label: FuzzyMatch
---

# `agrag.ingestion.resolve.comparators.FuzzyMatch` \{#agrag-ingestion-resolve-comparators-FuzzyMatch}

```python
FuzzyMatch(*, match_above:float = 0.97) -> None
```

Bases: <code>[Comparator](../resolver/Comparator.md)</code>

Fast-path accepter for near-identical names. Never returns NO_MATCH.

Whether two similar names are the same thing is asked after the commit,
where descriptions and passages are available.

**Attributes:**

- [**match_above**](#agrag-ingestion-resolve-comparators-FuzzyMatch-match_above) – A similarity score at or above this is a match.

**Functions:**

- [**compare**](#agrag-ingestion-resolve-comparators-FuzzyMatch-compare) – Return a verdict from token-sort-ratio similarity.
- [**compare_with_evidence**](#agrag-ingestion-resolve-comparators-FuzzyMatch-compare_with_evidence) – Compare two entities and include their token-sort similarity.

## `compare` \{#agrag-ingestion-resolve-comparators-FuzzyMatch-compare}

```python
compare(left:ExtractedEntity, right:ExtractedEntity) -> ComparisonVerdict
```

Return a verdict from token-sort-ratio similarity.

## `compare_with_evidence` \{#agrag-ingestion-resolve-comparators-FuzzyMatch-compare_with_evidence}

```python
compare_with_evidence(left:ExtractedEntity, right:ExtractedEntity) -> ComparisonResult
```

Compare two entities and include their token-sort similarity.

## `match_above` \{#agrag-ingestion-resolve-comparators-FuzzyMatch-match_above}

```python
match_above = match_above
```
