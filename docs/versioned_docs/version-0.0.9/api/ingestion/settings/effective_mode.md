---
title: agrag.ingestion.settings.effective_mode
sidebar_label: effective_mode
---

# `agrag.ingestion.settings.effective_mode` \{#agrag-ingestion-settings-effective_mode}

```python
effective_mode(settings:ExtractionSettings, llm_available:bool) -> Literal['gliner', 'hybrid', 'llm', 'client']
```

Return the run mode for one extraction run.

Client work stays active whether or not a server LLM is configured, so the
graph never degrades it. Hybrid degrades to GLiNER when no LLM is available.

**Parameters:**

- **settings** (<code>[ExtractionSettings](ExtractionSettings.md)</code>) – Settings for the run.
- **llm_available** (<code>bool</code>) – Whether an LLM extractor can serve the run.

**Returns:**

- <code>Literal['gliner', 'hybrid', 'llm', 'client']</code> – The mode the run uses.
