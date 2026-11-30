---
title: agrag.ingestion.client_work.enrichment.validate_enrichment_output
sidebar_label: validate_enrichment_output
---

# `agrag.ingestion.client_work.enrichment.validate_enrichment_output` \{#agrag-ingestion-client_work-enrichment-validate_enrichment_output}

```python
validate_enrichment_output(kind:EnrichmentKind, output:dict[str, object]) -> str | None
```

Return why a client output is invalid for its kind, or None when valid.

**Parameters:**

- **kind** (<code>[EnrichmentKind](../../../common/data_models/client_enrichment/EnrichmentKind.md)</code>) – The enrichment kind the output answers.
- **output** (<code>dict\[str, object\]</code>) – The client's result body.
