---
title: agrag.loaders.walk.load_prose_bytes
sidebar_label: load_prose_bytes
---

# `agrag.loaders.walk.load_prose_bytes` \{#agrag-loaders-walk-load_prose_bytes}

```python
load_prose_bytes(loader:Loader, source:SourceRef, data:bytes) -> Document
```

Read the one Document of a prose source whose bytes are already in memory.

The loader runs on the shared loader thread, off the event loop.

**Parameters:**

- **loader** (<code>[Loader](../base/Loader.md)</code>) – A prose loader, which yields one Document per source.
- **source** (<code>[SourceRef](../types/SourceRef.md)</code>) – The source the bytes came from.
- **data** (<code>bytes</code>) – The raw source bytes.

**Returns:**

- <code>[Document](../../common/data_models/document/Document-ref.md)</code> – The loaded Document.
