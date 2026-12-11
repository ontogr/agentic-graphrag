---
title: agrag.evidence.citation.find_uncited_sentences
sidebar_label: find_uncited_sentences
---

# `agrag.evidence.citation.find_uncited_sentences` \{#agrag-evidence-citation-find_uncited_sentences}

```python
find_uncited_sentences(text:str, valid_evidence_ids:Iterable[str]) -> list[str]
```

Return sentences without a citation to valid evidence.

Sentence boundaries are periods, question marks, or exclamation marks
followed by whitespace outside bracket groups and Markdown code spans.

**Parameters:**

- **text** (<code>str</code>) – Draft text to inspect.
- **valid_evidence_ids** (<code>Iterable\[str\]</code>) – Evidence ids that count as valid citations.

**Returns:**

- <code>list\[str\]</code> – Trimmed, non-empty sentences whose parsed citation ids are not valid.
