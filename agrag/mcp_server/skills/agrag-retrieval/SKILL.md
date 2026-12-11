---
name: agrag-retrieval
description: "Answer questions from stored documents with searches, fetched passages, navigation and citation checks."
---

# Retrieval

Call `search_evidence` first. Call `fetch_evidence` for every passage you plan to quote. Write the draft with a bracketed evidence id after each factual claim that a passage supports. Leave sentences about missing information or conflicting sources uncited. Call `check_citations` with the user's question and the whole draft.

Use `navigate_document_tree` to read the passages around a hit. Use `entity_search` and `explore_relationships` for named people, places and organizations. Use `search_themes` for questions that span many documents. Its themes reflect the last community run.

Use the returned `answer_markdown` as your answer. If `problems` lists a citation, follow its repair step and check the revised draft. Read `summary` for the answer status, uncited sentences and source details.

References:

- `references/citations.md` explains the citation verdicts and format.
