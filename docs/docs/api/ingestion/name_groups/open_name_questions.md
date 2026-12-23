---
title: agrag.ingestion.name_groups.open_name_questions
sidebar_label: open_name_questions
---

# `agrag.ingestion.name_groups.open_name_questions` \{#agrag-ingestion-name_groups-open_name_questions}

```python
open_name_questions(graph_store:_Reader, *, waiting:Collection[str], item_id:str | None = None) -> list[GroupQuestion]
```

Return the names with a mention that nobody has placed yet.

**Parameters:**

- **graph_store** (<code>\_Reader</code>) – Where the mentions live.
- **waiting** (<code>Collection\[str\]</code>) – Keys of documents whose mentions are left out.
- **item_id** (<code>str | None</code>) – When set, only the question with this id.

**Returns:**

- <code>list\[[GroupQuestion](GroupQuestion.md)\]</code> – The questions, ordered by type and name.
