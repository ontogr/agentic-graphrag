---
title: agrag.ingestion.match_questions.ask_llm
sidebar_label: ask_llm
---

# `agrag.ingestion.match_questions.ask_llm` \{#agrag-ingestion-match_questions-ask_llm}

```python
ask_llm(views:Sequence[QuestionView], *, schema:GraphSchema, concurrency:int = DEFAULT_LLM_CONCURRENCY, tracer:Tracer | None = None) -> tuple[dict[UUID, list[int]], int]
```

Ask the configured server LLM, several questions per call.

**Parameters:**

- **views** (<code>Sequence\[[QuestionView](QuestionView.md)\]</code>) – The questions to ask.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Supplies the type descriptions.
- **concurrency** (<code>int</code>) – Maximum calls at a time.
- **tracer** (<code>Tracer | None</code>) – Traces the calls.

**Returns:**

- <code>dict\[UUID, list\[int\]\]</code> – The chosen list numbers by asking entity, and the number of failed calls.
- <code>int</code> – A question without an answer is absent. Without LLM settings nothing is
- <code>tuple\[dict\[UUID, list\[int\]\], int\]</code> – asked.
