---
title: agrag.ingestion.client_work.enrichment.validate_enrichment_output
sidebar_label: validate_enrichment_output
---

# `agrag.ingestion.client_work.enrichment.validate_enrichment_output` \{#agrag-ingestion-client_work-enrichment-validate_enrichment_output}

```python
validate_enrichment_output(kind:EnrichmentKind, item_id:str, output:dict[str, object]) -> str | None
```

Return why a client output is invalid for its item, or None when valid.

**Parameters:**

- **kind** (<code>[EnrichmentKind](../../../common/data_models/client_enrichment/EnrichmentKind.md)</code>) – The enrichment kind the output answers.
- **item_id** (<code>str</code>) – The id of the item. A name question has the name prefix.
- **output** (<code>dict\[str, object\]</code>) – The client's result body.
