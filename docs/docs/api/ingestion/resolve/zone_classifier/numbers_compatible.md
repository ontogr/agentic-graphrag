---
title: agrag.ingestion.resolve.zone_classifier.numbers_compatible
sidebar_label: numbers_compatible
---

# `agrag.ingestion.resolve.zone_classifier.numbers_compatible` \{#agrag-ingestion-resolve-zone_classifier-numbers_compatible}

```python
numbers_compatible(names:set[str]) -> bool
```

Return whether the names can name one thing given the numbers in them.

Names with no numbers, or with the same number tokens, are compatible. A
shortened year such as `'37` is compatible with `1837` when the rest of
the name is equal, and only when the names hold one full year. The apostrophe
can be straight or typographic. Without an apostrophe, `37` is a different
number. The whole set is checked, so `'37` cannot join `1837` and `1937`
through two separate pairs.

**Parameters:**

- **names** (<code>set\[str\]</code>) – The names of one group, or of one candidate pair.

**Returns:**

- <code>bool</code> – False when the numbers in the names cannot belong to one thing.
