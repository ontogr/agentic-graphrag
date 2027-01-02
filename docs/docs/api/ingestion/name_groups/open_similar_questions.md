---
title: agrag.ingestion.name_groups.open_similar_questions
sidebar_label: open_similar_questions
---

# `agrag.ingestion.name_groups.open_similar_questions` \{#agrag-ingestion-name_groups-open_similar_questions}

```python
open_similar_questions(graph_store:_Reader, *, waiting:Collection[str]) -> tuple[list[GroupQuestion], list[OpenPair]]
```

Return the questions about similar names, and the pairs that need none.

A question shows every unit of the asking name, then whole names from its open
pairs in both directions, most alike first, until it has `SIMILAR_CARDS`
cards. A name that does not fit stays open and is asked later. The first name is
always shown.

**Parameters:**

- **graph_store** (<code>\_Reader</code>) – Where the pairs live.
- **waiting** (<code>Collection\[str\]</code>) – Keys of documents whose mentions are left out.

**Returns:**

- <code>list\[[GroupQuestion](GroupQuestion.md)\]</code> – The questions, the one that covers the most pairs of names with several
- <code>list\[[OpenPair](OpenPair.md)\]</code> – units first, and the pairs whose ends are one thing, kept apart, or names
- <code>tuple\[list\[[GroupQuestion](GroupQuestion.md)\], list\[[OpenPair](OpenPair.md)\]\]</code> – that can never be joined by now.
