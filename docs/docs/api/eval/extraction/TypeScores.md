---
title: agrag.eval.extraction.TypeScores
sidebar_label: TypeScores
---

# `agrag.eval.extraction.TypeScores` \{#agrag-eval-extraction-TypeScores}

Bases: <code>BaseModel</code>

Exact-match precision, recall, F1 and example count for one entity type.

**Attributes:**

- [**precision**](#agrag-eval-extraction-TypeScores-precision) (<code>float</code>) – Correct predictions over all predictions of the type.
- [**recall**](#agrag-eval-extraction-TypeScores-recall) (<code>float</code>) – Correct predictions over all gold entities of the type.
- [**f1**](#agrag-eval-extraction-TypeScores-f1) (<code>float</code>) – The harmonic mean of precision and recall.
- [**examples**](#agrag-eval-extraction-TypeScores-examples) (<code>int</code>) – Gold entities of the type, matched or missed.

## `examples` \{#agrag-eval-extraction-TypeScores-examples}

```python
examples: int
```

## `f1` \{#agrag-eval-extraction-TypeScores-f1}

```python
f1: float
```

## `precision` \{#agrag-eval-extraction-TypeScores-precision}

```python
precision: float
```

## `recall` \{#agrag-eval-extraction-TypeScores-recall}

```python
recall: float
```
