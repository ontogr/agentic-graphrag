---
title: agrag.ingestion.merge.resolve_description
sidebar_label: resolve_description
---

# `agrag.ingestion.merge.resolve_description` \{#agrag-ingestion-merge-resolve_description}

```python
resolve_description(candidates:list[object], *, settings:Any | None = None, client:Any | None = None, tracer:Tracer | None = None, type_descriptions:Sequence[SchemaTypeDescription] | None = None, llm_enabled:bool = True) -> tuple[object, bool, StageFailure | None]
```

Resolve a description field, trying LLM summarization.

A single distinct candidate needs no LLM call. Multiple candidates try
LLM summarization. On failure, fall back to concatenation. Inside
`no_llm_descriptions()`, multiple candidates join without a call.

**Parameters:**

- **candidates** (<code>list\[object\]</code>) – Candidate values in encounter order.
- **settings** (<code>Any | None</code>) – LLM settings for summarization. When omitted, load them from
  the environment. With no configured endpoint, join the descriptions
  and report a stage failure.
- **client** (<code>Any | None</code>) – An already-built BAML client for tests.
- **tracer** (<code>Tracer | None</code>) – Opens the `agrag.merge.resolve_description` span and the
  LLM call spans below it.
- **type_descriptions** (<code>Sequence\[[SchemaTypeDescription](../../common/data_models/graph_schema/SchemaTypeDescription.md)\] | None</code>) – Declared entity types for this batch, with their
  descriptions. Passed to the model as data.
- **llm_enabled** (<code>bool</code>) – Whether a model may summarize. False joins the distinct
  values without loading LLM settings or calling a model.

**Returns:**

- <code>tuple\[object, bool, [StageFailure](../../common/data_models/stage_failure/StageFailure.md) | None\]</code> – The resolved value, whether it conflicted, and an optional failure.
