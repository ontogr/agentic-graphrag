---
title: agrag.ingestion.match_questions.ask_sort_mentions
sidebar_label: ask_sort_mentions
---

# `agrag.ingestion.match_questions.ask_sort_mentions` \{#agrag-ingestion-match_questions-ask_sort_mentions}

```python
ask_sort_mentions(items:Sequence[PendingItem], *, rules:str, refusals:Mapping[str, str], tracer:Tracer | None = None) -> tuple[dict[str, dict[str, object]], dict[str, Exception]]
```

Ask the configured server LLM to sort the mentions of each name question.

**Parameters:**

- **items** (<code>Sequence\[[PendingItem](../../common/data_models/client_enrichment/PendingItem.md)\]</code>) – Questions as a client gets them, each with its item id.
- **rules** (<code>str</code>) – The sorting rules, shared with the client instructions.
- **refusals** (<code>Mapping\[str, str\]</code>) – The reason each item's earlier answer was refused, by item id.
- **tracer** (<code>Tracer | None</code>) – Traces the call.

**Returns:**

- <code>dict\[str, dict\[str, object\]\]</code> – The answer of each item the reply covers, as `groups` and `uncertain`,
- <code>dict\[str, Exception\]</code> – and the error of the call when it failed. Without LLM settings nothing is
- <code>tuple\[dict\[str, dict\[str, object\]\], dict\[str, Exception\]\]</code> – asked.
