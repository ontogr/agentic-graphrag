---
title: agrag.ingestion.client_work.matches.pairs_from_resolution
sidebar_label: pairs_from_resolution
---

# `agrag.ingestion.client_work.matches.pairs_from_resolution` \{#agrag-ingestion-client_work-matches-pairs_from_resolution}

```python
pairs_from_resolution(batch:object, mention_to_entity:Mapping[int, UUID]) -> list[UnverifiedPair]
```

Map a resolution batch's undecided pairs to stable entity ids.

**Parameters:**

- **batch** (<code>object</code>) – A `BatchResolution` holding `result` and `persisted_ids`.
- **mention_to_entity** (<code>Mapping\[int, UUID\]</code>) – Final entity id for each mention index.

**Returns:**

- <code>list\[[UnverifiedPair](../../../common/data_models/client_enrichment/UnverifiedPair.md)\]</code> – Pairs with distinct endpoints, in the resolver's index order.
