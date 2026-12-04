---
title: agrag.embedding.readiness.embedding_model_state
sidebar_label: embedding_model_state
---

# `agrag.embedding.readiness.embedding_model_state` \{#agrag-embedding-readiness-embedding_model_state}

```python
embedding_model_state(settings:EmbeddingSettings, *, artifact:ModelArtifact = GRANITE_ARTIFACT) -> ModelReadiness
```

Report whether the embedding model is ready, without downloading.

**Parameters:**

- **settings** (<code>[EmbeddingSettings](../settings/EmbeddingSettings.md)</code>) – Embedder settings. See `prepare_embedding_model`.
- **artifact** (<code>[ModelArtifact](ModelArtifact.md)</code>) – The pinned files the cache must hold.

**Returns:**

- <code>[ModelReadiness](ModelReadiness.md)</code> – `ready` when the cached snapshot verifies. `preparing` while a worker
- <code>[ModelReadiness](ModelReadiness.md)</code> – holds the download lock, or with the cause `not downloaded yet` when
- <code>[ModelReadiness](ModelReadiness.md)</code> – nothing is downloaded and no failure is recorded. `failed` with the
- <code>[ModelReadiness](ModelReadiness.md)</code> – cause of the last failed preparation when a failure is recorded.
- <code>[ModelReadiness](ModelReadiness.md)</code> – Models without a managed artifact are always `ready`.
