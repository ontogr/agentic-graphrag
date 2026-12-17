---
title: agrag.ingestion.client_work.extraction.unknown_type_errors
sidebar_label: unknown_type_errors
---

# `agrag.ingestion.client_work.extraction.unknown_type_errors` \{#agrag-ingestion-client_work-extraction-unknown_type_errors}

```python
unknown_type_errors(reply:ExtractionReply, schema:GraphSchema) -> list[WorkResultError]
```

Return the errors of a reply that uses types the schema does not declare.

`convert_reply` drops such items. A client that just sent the reply can
still correct it, so the result is refused instead.

**Parameters:**

- **reply** (<code>[ExtractionReply](../../../common/data_models/extraction_reply/ExtractionReply.md)</code>) – The parsed reply.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – The types the reply must use.

**Returns:**

- <code>list\[[WorkResultError](../../../common/data_models/client_work/WorkResultError.md)\]</code> – One error for the entities and one for the relations, when needed.
