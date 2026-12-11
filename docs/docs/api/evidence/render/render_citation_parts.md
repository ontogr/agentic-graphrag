---
title: agrag.evidence.render.render_citation_parts
sidebar_label: render_citation_parts
---

# `agrag.evidence.render.render_citation_parts` \{#agrag-evidence-render-render_citation_parts}

```python
render_citation_parts(answer:str, valid_ids:Sequence[str], fetched:Sequence[FetchOutcome], *, source_link_roots:dict[str, str] | None = None, max_sources:int | None = None) -> tuple[str, list[CitationSource], list[FetchOutcome]]
```

Number citations and collect sources before applying a response budget.
