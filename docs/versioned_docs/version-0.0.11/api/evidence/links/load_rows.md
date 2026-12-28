---
title: agrag.evidence.links.load_rows
sidebar_label: load_rows
---

# `agrag.evidence.links.load_rows` \{#agrag-evidence-links-load_rows}

```python
load_rows(view:EvidenceView, page:Sequence[tuple[HandleKind, str]]) -> dict[tuple[HandleKind, str], Record]
```

Return the records of one page of rows. A failed read leaves its kind out.
