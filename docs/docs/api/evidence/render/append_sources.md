---
title: agrag.evidence.render.append_sources
sidebar_label: append_sources
---

# `agrag.evidence.render.append_sources` \{#agrag-evidence-render-append_sources}

```python
append_sources(answer:str, sources:Sequence[CitationSource]) -> str
```

Append a Sources list with one entry for each numbered source.

A source with an HTTP(S) address links to it. A local source shows its path
and line or page range once, as plain text.

**Parameters:**

- **answer** (<code>str</code>) – The rendered answer to extend.
- **sources** (<code>Sequence\[[CitationSource](../../common/data_models/evidence/CitationSource.md)\]</code>) – Numbered sources, listed in the order given.

**Returns:**

- <code>str</code> – The answer, followed by a Sources heading when there is at least one source.
