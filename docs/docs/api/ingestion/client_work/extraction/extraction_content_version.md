---
title: agrag.ingestion.client_work.extraction.extraction_content_version
sidebar_label: extraction_content_version
---

# `agrag.ingestion.client_work.extraction.extraction_content_version` \{#agrag-ingestion-client_work-extraction-extraction_content_version}

```python
extraction_content_version(chunk_id:UUID, content_hash:str, extraction_fingerprint:str | None, schema_fingerprint:str | None, *, current_schema_fingerprint:str, prompt_id:str, source_name:SourceName | None = None) -> str
```

Return the hash of the inputs that determine one extraction item.
