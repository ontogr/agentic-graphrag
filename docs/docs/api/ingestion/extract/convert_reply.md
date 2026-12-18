---
title: agrag.ingestion.extract.convert_reply
sidebar_label: convert_reply
---

# `agrag.ingestion.extract.convert_reply` \{#agrag-ingestion-extract-convert_reply}

```python
convert_reply(reply:ExtractionReply, chunk:Chunk, schema:GraphSchema, *, source_name:SourceName | None = None) -> ExtractionResult
```

Turn one typed reply into an extraction result for a single chunk.

An entity keeps the span `locate_mentions` finds in `chunk.text`. An
item with a blank name or endpoint is counted as `missing_field`, and
one with an undeclared or blank label as `unknown_label`. An entity
whose text is not in the chunk is counted as `not_in_text`, unless it is
the single marked entity grounded in the title or file name. That entity has no
character span. A relation is kept when both endpoints name kept entities
and the schema allows the pair. Its quote is kept when the chunk holds it.
A relation whose endpoint text is missing is counted as `not_in_text` or
`unresolved_endpoint`, and a disallowed pair as
`off_pattern`. Every item not kept produces one counted drop.

**Parameters:**

- **reply** (<code>[ExtractionReply](../../common/data_models/extraction_reply/ExtractionReply.md)</code>) – The model reply, already parsed into the shared reply model.
- **chunk** (<code>[Chunk](../../common/data_models/chunk/Chunk-ref.md)</code>) – The chunk the model read. Its id must be set.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The types extraction validates against.
- **source_name** (<code>[SourceName](../../common/data_models/document/SourceName.md) | None</code>) – The title and file name that can ground one marked source entity.

**Returns:**

- <code>[ExtractionResult](../../common/data_models/extraction/ExtractionResult.md)</code> – The entities, relations and drop counts for this chunk.

**Raises:**

- <code>ValueError</code> – `chunk.id` is `None`.
