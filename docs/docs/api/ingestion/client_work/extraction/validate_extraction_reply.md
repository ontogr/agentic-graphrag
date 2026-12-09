---
title: agrag.ingestion.client_work.extraction.validate_extraction_reply
sidebar_label: validate_extraction_reply
---

# `agrag.ingestion.client_work.extraction.validate_extraction_reply` \{#agrag-ingestion-client_work-extraction-validate_extraction_reply}

```python
validate_extraction_reply(output:Mapping[str, object]) -> tuple[ExtractionReply | None, list[WorkResultError]]
```

Parse one client extraction result into the shared reply model.

A malformed item never rejects the result. Each unreadable field falls
back to "" or {}, a non-object element becomes an all-blank item, and
unknown keys are ignored, so `convert_reply` and `validate_extraction`
can drop and count them. The result is refused only when it cannot be read
as a whole: a non-empty output with neither `entities` nor `relations`,
or one of those keys holding a value that is neither a list nor null.

**Parameters:**

- **output** (<code>Mapping\[str, object\]</code>) – The result body submitted by the client.

**Returns:**

- <code>tuple\[[ExtractionReply](../../../common/data_models/extraction_reply/ExtractionReply.md) | None, list\[[WorkResultError](../../../common/data_models/client_work/WorkResultError.md)\]\]</code> – The parsed reply and no errors, or `None` with the error found.
