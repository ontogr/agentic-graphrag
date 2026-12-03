---
title: agrag.ingestion.resolve.comparators.ExactMatch
sidebar_label: ExactMatch
---

# `agrag.ingestion.resolve.comparators.ExactMatch` \{#agrag-ingestion-resolve-comparators-ExactMatch}

Bases: <code>[Comparator](../resolver/Comparator.md)</code>

Matches when normalized text is identical. Never returns NO_MATCH.

**Functions:**

- [**compare**](#agrag-ingestion-resolve-comparators-ExactMatch-compare) – Return MATCH on identical normalized text, else UNCERTAIN.
- [**compare_with_evidence**](#agrag-ingestion-resolve-comparators-ExactMatch-compare_with_evidence) – Compare two entities and retain any available decision evidence.

## `compare` \{#agrag-ingestion-resolve-comparators-ExactMatch-compare}

```python
compare(left:ExtractedEntity, right:ExtractedEntity) -> ComparisonVerdict
```

Return MATCH on identical normalized text, else UNCERTAIN.

## `compare_with_evidence` \{#agrag-ingestion-resolve-comparators-ExactMatch-compare_with_evidence}

```python
compare_with_evidence(left:ExtractedEntity, right:ExtractedEntity) -> ComparisonResult
```

Compare two entities and retain any available decision evidence.
