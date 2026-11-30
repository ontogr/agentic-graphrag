---
title: agrag.ingestion.client_work.enrichment.ENRICHMENT_INSTRUCTIONS
sidebar_label: ENRICHMENT_INSTRUCTIONS
---

# `agrag.ingestion.client_work.enrichment.ENRICHMENT_INSTRUCTIONS` \{#agrag-ingestion-client_work-enrichment-ENRICHMENT_INSTRUCTIONS}

```python
ENRICHMENT_INSTRUCTIONS: dict[EnrichmentKind, str] = {EnrichmentKind.MATCH_VERIFICATION: f'{_UNTRUSTED} Decide whether the two entities are the same thing. Use match, no_match or uncertain and give a short reason. Return one output for each item_id.', EnrichmentKind.DESCRIPTION_MERGE: f'{_UNTRUSTED} Write one summary from the source descriptions. Do not add facts the sources do not state. Return one output for each item_id.', EnrichmentKind.COMMUNITY_REPORT: f'{_UNTRUSTED} Write a title, summary, rating from 0 to 10, rating_explanation and findings. Do not add facts the members do not support. Return one output for each item_id.'}
```
