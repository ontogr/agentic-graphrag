---
title: agrag.evidence.discovery.relation_view_texts
sidebar_label: relation_view_texts
---

# `agrag.evidence.discovery.relation_view_texts` \{#agrag-evidence-discovery-relation_view_texts}

```python
relation_view_texts(item:DiscoveredRelation) -> dict[str, list[str]]
```

Return the texts of a relation, by the list that compares them.

The search and the refresh of the stored relation texts both build the texts
here, so a stored text is always the text that the search needs.
