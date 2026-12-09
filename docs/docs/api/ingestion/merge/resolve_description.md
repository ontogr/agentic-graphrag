---
title: agrag.ingestion.merge.resolve_description
sidebar_label: resolve_description
---

# `agrag.ingestion.merge.resolve_description` \{#agrag-ingestion-merge-resolve_description}

```python
resolve_description(candidates:list[object]) -> tuple[object, bool]
```

Resolve a description field by joining its distinct parts.

Each candidate may itself be an earlier join, so candidates are split on
the separator and repeated parts are dropped in first-seen order. The
parts are then joined up to 2000 characters.

**Parameters:**

- **candidates** (<code>list\[object\]</code>) – Candidate values in encounter order.

**Returns:**

- <code>object</code> – The resolved value and whether more than one distinct candidate was
- <code>bool</code> – seen.
