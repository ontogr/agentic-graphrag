---
title: agrag.ingestion.extract.load_extraction_llm_settings
sidebar_label: load_extraction_llm_settings
---

# `agrag.ingestion.extract.load_extraction_llm_settings` \{#agrag-ingestion-extract-load_extraction_llm_settings}

```python
load_extraction_llm_settings() -> ExtractionLLMSettings | None
```

Return extraction LLM settings, or None when no endpoint is configured.

`EXTRACTION_LLM_*` is read first. Only a missing client list falls back
to `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL_NAME`.

**Returns:**

- <code>[ExtractionLLMSettings](ExtractionLLMSettings.md) | None</code> – Settings for the configured endpoint, or None when neither source is set.

**Raises:**

- <code>SettingsError</code> – The configured client list cannot be decoded.
- <code>ValidationError</code> – A supplied setting is invalid.
