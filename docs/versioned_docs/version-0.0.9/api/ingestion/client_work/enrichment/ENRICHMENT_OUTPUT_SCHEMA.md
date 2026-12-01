---
title: agrag.ingestion.client_work.enrichment.ENRICHMENT_OUTPUT_SCHEMA
sidebar_label: ENRICHMENT_OUTPUT_SCHEMA
---

# `agrag.ingestion.client_work.enrichment.ENRICHMENT_OUTPUT_SCHEMA` \{#agrag-ingestion-client_work-enrichment-ENRICHMENT_OUTPUT_SCHEMA}

```python
ENRICHMENT_OUTPUT_SCHEMA: dict[EnrichmentKind, dict[str, object]] = {EnrichmentKind.MATCH_VERIFICATION: {'type': 'object', 'properties': {'verdict': {'enum': ['match', 'no_match', 'uncertain']}, 'reasoning': {'type': 'string'}}, 'required': ['verdict'], 'additionalProperties': False}, EnrichmentKind.DESCRIPTION_MERGE: {'type': 'object', 'properties': {'description': {'type': 'string', 'minLength': 1, 'maxLength': 2000}}, 'required': ['description'], 'additionalProperties': False}, EnrichmentKind.COMMUNITY_REPORT: {'type': 'object', 'properties': {'title': {'type': 'string'}, 'summary': {'type': 'string'}, 'rating': {'type': 'number', 'minimum': 0, 'maximum': 10}, 'rating_explanation': {'type': 'string'}, 'findings': {'type': 'array', 'items': {'type': 'string'}}}, 'required': ['title', 'summary', 'rating', 'rating_explanation'], 'additionalProperties': False}}
```
