---
title: agrag.ingestion.client_work.extraction.attach_llm_work
sidebar_label: attach_llm_work
---

# `agrag.ingestion.client_work.extraction.attach_llm_work` \{#agrag-ingestion-client_work-extraction-attach_llm_work}

```python
attach_llm_work(chunks:Sequence[Chunk], llm_work:Mapping[UUID, ChunkLlmWork]) -> list[Chunk]
```

Return copies of `chunks` carrying their recorded language work.

**Parameters:**

- **chunks** (<code>Sequence\[[Chunk](../../../common/data_models/chunk/Chunk-ref.md)\]</code>) – The chunks of one extraction batch.
- **llm_work** (<code>Mapping\[UUID, [ChunkLlmWork](../../../common/data_models/client_work/ChunkLlmWork.md)\]</code>) – Work keyed by chunk id. Chunks without an entry are returned
  unchanged.

**Returns:**

- <code>list\[[Chunk](../../../common/data_models/chunk/Chunk-ref.md)\]</code> – The chunks to pass into the write pipeline.
