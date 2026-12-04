---
title: agrag.eval.extraction.per_type_scores
sidebar_label: per_type_scores
---

# `agrag.eval.extraction.per_type_scores` \{#agrag-eval-extraction-per_type_scores}

```python
per_type_scores(metrics:Iterable[ScoreMetric]) -> dict[str, TypeScores]
```

Pool exact per-label counts over measured entity metrics.

**Parameters:**

- **metrics** (<code>Iterable\[[ScoreMetric](../adapter/ScoreMetric.md)\]</code>) – Measured entity quality metrics, one per case.

**Returns:**

- <code>dict\[str, [TypeScores](TypeScores.md)\]</code> – Exact scores and the gold example count for each entity label.

**Raises:**

- <code>ValueError</code> – A metric has no per-label breakdown.
