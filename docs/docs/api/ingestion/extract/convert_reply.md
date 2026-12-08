---
title: agrag.ingestion.extract.convert_reply
sidebar_label: convert_reply
---

# `agrag.ingestion.extract.convert_reply` \{#agrag-ingestion-extract-convert_reply}

```python
convert_reply(reply:ExtractionReply, chunk:Chunk, schema:GraphSchema) -> ExtractionResult
```

Turn one typed reply into an extraction result for a single chunk.

An entity keeps the span `locate_mentions` finds in `chunk.text`. An
entity whose label the schema does not declare is counted as
`unknown_label`, and one whose text is not in the chunk as
`not_in_text`. A relation is kept when both endpoints name kept entities
and the schema allows the pair. A relation with an undeclared label is
counted as `unknown_label`, one whose endpoint text is missing as
`not_in_text` or `unresolved_endpoint`, and a disallowed pair as
`off_pattern`. Every item not kept produces one counted drop.

**Parameters:**

- **reply** (<code>[ExtractionReply](../../common/data_models/extraction_reply/ExtractionReply.md)</code>) – The model reply, already parsed into the shared reply model.
- **chunk** (<code>[Chunk](../../common/data_models/chunk/Chunk-ref.md)</code>) – The chunk the model read. Its id must be set.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The types extraction validates against.

**Returns:**

- <code>[ExtractionResult](../../common/data_models/extraction/ExtractionResult.md)</code> – The entities, relations and drop counts for this chunk.

**Raises:**

- <code>ValueError</code> – `chunk.id` is `None`.
