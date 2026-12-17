---
title: agrag.common.data_models.relation.quotes_by_chunk
sidebar_label: quotes_by_chunk
---

# `agrag.common.data_models.relation.quotes_by_chunk` \{#agrag-common-data_models-relation-quotes_by_chunk}

```python
quotes_by_chunk(stored:Sequence[str]) -> dict[str, str]
```

Return the stored quote of each chunk, by chunk id.

A chunk has at most one stored quote. If a list still holds more than one
for a chunk, the first one listed is returned.
