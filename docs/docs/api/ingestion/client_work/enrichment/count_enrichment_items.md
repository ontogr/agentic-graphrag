---
title: agrag.ingestion.client_work.enrichment.count_enrichment_items
sidebar_label: count_enrichment_items
---

# `agrag.ingestion.client_work.enrichment.count_enrichment_items` \{#agrag-ingestion-client_work-enrichment-count_enrichment_items}

```python
count_enrichment_items(kind:EnrichmentKind, graph_store:GraphStore) -> int
```

Count every pending item of one enrichment kind.

**Parameters:**

- **kind** (<code>[EnrichmentKind](../../../common/data_models/client_enrichment/EnrichmentKind.md)</code>) – The enrichment kind to count.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – Store to read.
