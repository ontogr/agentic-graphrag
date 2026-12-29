---
title: agrag.ingestion.extract.with_extraction_id
sidebar_label: with_extraction_id
---

# `agrag.ingestion.extract.with_extraction_id` \{#agrag-ingestion-extract-with_extraction_id}

```python
with_extraction_id(result:ExtractionResult) -> ExtractionResult
```

Return the final result of one passage with one extraction id on its entities.

The id hashes the passage id and the entities, relations and claims, so the same
passage with the same content always gets the same id, and a changed
extraction gets a new one. Scores, timing, extractor names and drop
counts are left out.

**Parameters:**

- **result** (<code>[ExtractionResult](../../common/data_models/extraction/ExtractionResult.md)</code>) – The settled result of one passage, with relation indices into
  its own entity list.

**Returns:**

- <code>[ExtractionResult](../../common/data_models/extraction/ExtractionResult.md)</code> – A copy of the result whose entities all carry the id. A result without
- <code>[ExtractionResult](../../common/data_models/extraction/ExtractionResult.md)</code> – entities is returned unchanged.
