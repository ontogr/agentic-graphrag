---
title: agrag.embedding.readiness.prepare_embedding_model
sidebar_label: prepare_embedding_model
---

# `agrag.embedding.readiness.prepare_embedding_model` \{#agrag-embedding-readiness-prepare_embedding_model}

```python
prepare_embedding_model(settings:EmbeddingSettings, *, artifact:ModelArtifact = GRANITE_ARTIFACT, downloader:Downloader | None = None, retry_delay_seconds:float = _RETRY_DELAY_SECONDS) -> ModelReadiness
```

Download and verify the embedding model if the cache lacks it.

Blocks until the artifact is ready or the attempts are used up. Callers in
async code run it in a worker thread. Concurrent callers, in this process or
another, share one download: a cross-process lock per artifact and revision
makes the others wait and then find the verified snapshot.

Models without a managed artifact return `ready` without downloading.
FastEmbed fetches those on first use.

**Parameters:**

- **settings** (<code>[EmbeddingSettings](../settings/EmbeddingSettings.md)</code>) – Embedder settings. `cache_folder` selects where the managed
  artifact is stored.
- **artifact** (<code>[ModelArtifact](ModelArtifact.md)</code>) – The pinned files to fetch and verify.
- **downloader** (<code>[Downloader](Downloader.md) | None</code>) – Writes the artifact's files into an empty directory. None
  fetches them from the Hugging Face Hub.
- **retry_delay_seconds** (<code>float</code>) – Pause between failed attempts.

**Returns:**

- <code>[ModelReadiness](ModelReadiness.md)</code> – `ready` once a verified snapshot is published, or `failed` with the
- <code>[ModelReadiness](ModelReadiness.md)</code> – cause of the last attempt after 3 attempts in total.
