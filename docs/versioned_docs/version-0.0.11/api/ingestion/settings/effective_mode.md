---
title: agrag.ingestion.settings.effective_mode
sidebar_label: effective_mode
---

# `agrag.ingestion.settings.effective_mode` \{#agrag-ingestion-settings-effective_mode}

```python
effective_mode(settings:ExtractionSettings) -> Literal['gliner', 'hybrid', 'llm', 'client']
```

Return the run mode for one extraction run.

Client extraction is used for MCP language model modes.

**Parameters:**

- **settings** (<code>[ExtractionSettings](ExtractionSettings.md)</code>) – Settings for the run.

**Returns:**

- <code>Literal['gliner', 'hybrid', 'llm', 'client']</code> – The mode the run uses.
