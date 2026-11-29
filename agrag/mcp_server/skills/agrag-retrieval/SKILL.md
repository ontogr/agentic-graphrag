---
name: agrag-retrieval
description: "Answer questions from stored documents with searches, fetched passages, navigation and citation checks."
---

# Retrieval

Call `search_evidence` first. Call `fetch_evidence` for every passage you plan to quote. Call `check_citations` before you answer.

Use `navigate_document_tree` to read the passages around a hit. Use `entity_search` and `explore_relationships` for named people, places and organizations. Use `search_themes` for questions that span many documents. Its themes reflect the last community run.

Build numbered references from the `citation_markdown` of each complete fetch. Only HTTP(S) URLs from stored source titles are links. A source with a local path is a non-link reference. Link rendering depends on the client. Never build an address from an evidence id or a document key.

References:

- `references/citations.md` explains the citation verdicts and format.
