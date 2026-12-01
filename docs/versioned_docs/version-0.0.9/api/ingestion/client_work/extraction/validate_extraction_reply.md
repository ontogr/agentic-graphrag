---
title: agrag.ingestion.client_work.extraction.validate_extraction_reply
sidebar_label: validate_extraction_reply
---

# `agrag.ingestion.client_work.extraction.validate_extraction_reply` \{#agrag-ingestion-client_work-extraction-validate_extraction_reply}

```python
validate_extraction_reply(output:Mapping[str, object], chunk:Chunk, schema:GraphSchema) -> tuple[ExtractionReply | None, list[WorkResultError]]
```

Validate one client result against the schema and its source chunk.

Every known entity text must be copied exactly from the chunk, and every
label must be declared. A result with an error is refused before any write
job starts, and the returned errors tell the client what to change.

**Parameters:**

- **output** (<code>Mapping\[str, object\]</code>) – The result body submitted by the client.
- **chunk** (<code>[Chunk](../../../common/data_models/chunk/Chunk-ref.md)</code>) – The chunk the client read. It is untrusted input.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – The schema the result must conform to.

**Returns:**

- <code>tuple\[[ExtractionReply](../../../common/data_models/extraction_reply/ExtractionReply.md) | None, list\[[WorkResultError](../../../common/data_models/client_work/WorkResultError.md)\]\]</code> – The validated reply and no errors, or `None` with the errors found.
