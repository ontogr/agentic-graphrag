---
title: agrag.evidence.render.render_citation_parts
sidebar_label: render_citation_parts
---

# `agrag.evidence.render.render_citation_parts` \{#agrag-evidence-render-render_citation_parts}

```python
render_citation_parts(answer:str, valid_ids:Sequence[str], fetched:Sequence[FetchOutcome], *, max_sources:int | None = None) -> tuple[str, list[CitationSource], list[FetchOutcome]]
```

Number citations and collect sources before applying a response budget.

A citation is replaced only when every id in its group resolves to a complete
fetch. Code spans and existing Markdown links stay unchanged.

**Parameters:**

- **answer** (<code>str</code>) – Answer containing square-bracket evidence IDs, alone or grouped.
- **valid_ids** (<code>Sequence\[str\]</code>) – IDs accepted by the final citation validation pass.
- **fetched** (<code>Sequence\[[FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]</code>) – Fetch outcomes from the same session or run.
- **max_sources** (<code>int | None</code>) – The most source numbers to keep. Markers for later sources
  are removed. None keeps every source.

**Returns:**

- <code>tuple\[str, list\[[CitationSource](../../common/data_models/evidence/CitationSource.md)\], list\[[FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]\]</code> – The rendered answer, the numbered sources, and the fetched sources.
