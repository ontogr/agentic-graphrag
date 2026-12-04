---
title: agrag.ingestion.merge.no_llm_descriptions
sidebar_label: no_llm_descriptions
---

# `agrag.ingestion.merge.no_llm_descriptions` \{#agrag-ingestion-merge-no_llm_descriptions}

```python
no_llm_descriptions() -> Generator[None]
```

Keep description merges inside this context free of provider calls.

Conflicting descriptions are joined instead of sent to a summarization
model. The setting follows the current async task, so jobs and their
post-commit cleanup inherit it.
