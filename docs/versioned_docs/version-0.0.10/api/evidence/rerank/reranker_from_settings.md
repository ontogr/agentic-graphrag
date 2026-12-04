---
title: agrag.evidence.rerank.reranker_from_settings
sidebar_label: reranker_from_settings
---

# `agrag.evidence.rerank.reranker_from_settings` \{#agrag-evidence-rerank-reranker_from_settings}

```python
reranker_from_settings(settings:RetrievalSettings) -> CrossEncoderReranker | None
```

Build the reranker the retrieval settings configure, or `None`.

Never loads the model; loading happens on the first rerank call or an
explicit `warm_up`.

**Parameters:**

- **settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md)</code>) – The retrieval settings to read.

**Returns:**

- <code>[CrossEncoderReranker](CrossEncoderReranker.md) | None</code> – A `CrossEncoderReranker` when enabled, otherwise `None`.
