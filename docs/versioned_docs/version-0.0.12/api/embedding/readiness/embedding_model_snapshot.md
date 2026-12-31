---
title: agrag.embedding.readiness.embedding_model_snapshot
sidebar_label: embedding_model_snapshot
---

# `agrag.embedding.readiness.embedding_model_snapshot` \{#agrag-embedding-readiness-embedding_model_snapshot}

```python
embedding_model_snapshot(settings:EmbeddingSettings) -> Path
```

Return the verified snapshot directory of the default embedding model.

Downloads the artifact when the cache lacks it. Blocks, so call it from a
worker thread.

**Parameters:**

- **settings** (<code>[EmbeddingSettings](../settings/EmbeddingSettings.md)</code>) – Embedder settings with the default model.

**Returns:**

- <code>Path</code> – The directory holding the verified model files.

**Raises:**

- <code>[ModelPreparationError](ModelPreparationError.md)</code> – All 3 attempts in total failed, or the model has
  no managed artifact.
