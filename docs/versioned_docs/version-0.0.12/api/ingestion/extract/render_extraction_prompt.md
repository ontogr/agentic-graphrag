---
title: agrag.ingestion.extract.render_extraction_prompt
sidebar_label: render_extraction_prompt
---

# `agrag.ingestion.extract.render_extraction_prompt` \{#agrag-ingestion-extract-render_extraction_prompt}

```python
render_extraction_prompt(chunk_text:str, section:str | None, candidates:Sequence[ExtractedEntity] | None, schema:GraphSchema, *, source_name:SourceName | None = None) -> tuple[str, str]
```

Render the extraction prompt without calling a model.

Client work hands this prompt to the client's model, so the BAML extractor
and the client model read the same instructions, types and passage. The
passage is shown as numbered sentences, which claims cite by number.

**Parameters:**

- **chunk_text** (<code>str</code>) – The passage to extract from.
- **section** (<code>str | None</code>) – The heading path as one line, or None to leave it out.
- **candidates** (<code>Sequence\[[ExtractedEntity](../../common/data_models/extraction/ExtractedEntity.md)\] | None</code>) – Entities an earlier extractor kept, or None.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The entity and relation types the prompt offers.
- **source_name** (<code>[SourceName](../../common/data_models/document/SourceName.md) | None</code>) – The title and file name for references to the document itself.

**Returns:**

- <code>tuple\[str, str\]</code> – The system message and the user message, as text.
