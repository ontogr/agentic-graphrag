---
title: agrag.evidence.citation.resolve_citation_handles
sidebar_label: resolve_citation_handles
---

# `agrag.evidence.citation.resolve_citation_handles` \{#agrag-evidence-citation-resolve_citation_handles}

```python
resolve_citation_handles(text:str, evidence_id_of:Callable[[str], str | None]) -> str
```

Replace each handle inside citation brackets with the evidence id it names.

A token that `evidence_id_of` does not resolve stays as written, so the
citation check reports it. Code spans and Markdown links stay unchanged.

**Parameters:**

- **text** (<code>str</code>) – The answer text.
- **evidence_id_of** (<code>Callable\\[[str\], str | None\]</code>) – Returns the evidence id of a handle, or None.

**Returns:**

- <code>str</code> – The text with the resolved handles replaced.
