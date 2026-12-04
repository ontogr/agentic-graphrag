---
title: agrag.embedding.readiness
sidebar_label: readiness
---

# `agrag.embedding.readiness` \{#agrag-embedding-readiness}

Prepare the default embedding model artifact and report whether it is ready.

**Classes:**

- [**ModelArtifact**](ModelArtifact.md) – A pinned set of model files published under one revision.
- [**ModelPreparationError**](ModelPreparationError.md) – The embedding model artifact could not be downloaded and verified.
- [**ModelReadiness**](ModelReadiness.md) – The state of the embedding model artifact.

**Functions:**

- [**embedding_model_snapshot**](embedding_model_snapshot.md) – Return the verified snapshot directory of the default embedding model.
- [**embedding_model_state**](embedding_model_state.md) – Report whether the embedding model is ready, without downloading.
- [**prepare_embedding_model**](prepare_embedding_model.md) – Download and verify the embedding model if the cache lacks it.

**Attributes:**

- [**Downloader**](Downloader.md) –
- [**GRANITE_ARTIFACT**](GRANITE_ARTIFACT.md) –
- [**GRANITE_MODEL**](GRANITE_MODEL.md) –
