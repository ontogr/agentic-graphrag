---
title: agrag.ingestion.client_work.extraction.extraction_output_schema
sidebar_label: extraction_output_schema
---

# `agrag.ingestion.client_work.extraction.extraction_output_schema` \{#agrag-ingestion-client_work-extraction-extraction_output_schema}

```python
extraction_output_schema(schema:GraphSchema) -> dict[str, object]
```

Build the JSON schema for one client extraction result.

Properties appear only when an entity type declares them, and relations
appear only when the schema declares relation types. Proposal fields let a
client report grounded new types for later review.
