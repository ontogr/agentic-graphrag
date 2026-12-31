---
title: agrag.evidence.view.ViewChangedError
sidebar_label: ViewChangedError
---

# `agrag.evidence.view.ViewChangedError` \{#agrag-evidence-view-ViewChangedError}

```python
ViewChangedError() -> None
```

Bases: <code>ValueError</code>

The view cannot be used for this call. Open a new one.

The message is the same for another view, another scope and changed documents, so
it does not tell what changed.
