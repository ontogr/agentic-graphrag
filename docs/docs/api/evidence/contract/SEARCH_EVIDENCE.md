---
title: agrag.evidence.contract.SEARCH_EVIDENCE
sidebar_label: SEARCH_EVIDENCE
---

# `agrag.evidence.contract.SEARCH_EVIDENCE` \{#agrag-evidence-contract-SEARCH_EVIDENCE}

```python
SEARCH_EVIDENCE = 'Search the configured documents for passages that match a query, by keyword, by meaning, or both. Hits come from the latest ingest of each document and include an evidence id, the whole passage text, heading path, publication date and source lines when known. A score orders hits and is not a confidence. When has_more is true, more matching passages rank after these hits: pass next_cursor as cursor with the same query and mode to read on. coverage is exhausted when every index ran out of candidates, ceiling when an index reached the candidate maximum, interrupted when part of the search failed, and unknown when no index was read. No hits does not prove that the documents lack the information. Use this tool for passages. Use entity_search when the question names a thing, and search_themes for broad questions that span many documents. Pass the evidence ids of the hits you use to fetch_evidence before citing them.'
```
