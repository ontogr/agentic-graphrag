---
title: agrag.evidence.guide.started_text
sidebar_label: started_text
---

# `agrag.evidence.guide.started_text` \{#agrag-evidence-guide-started_text}

```python
started_text(view:EvidenceView) -> str
```

Return the guide with the schema of the graph that a view shows.

The guide is the packaged retrieval skill without its frontmatter. A host that
puts the guide into the context of a model before the first call uses this text.
The MCP retrieval tool `agrag_get_started` returns the same text.
