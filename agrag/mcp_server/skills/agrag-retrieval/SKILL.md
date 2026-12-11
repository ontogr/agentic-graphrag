---
name: agrag-retrieval
description: "Answer questions from stored documents with searches, fetched passages, navigation and citation checks."
---

# Retrieval

Call `agrag_search_evidence` first. Call `agrag_fetch_evidence` for every passage you plan to quote. Write the draft with a bracketed evidence id after each factual claim that a passage supports. Leave sentences about missing information or conflicting sources uncited. Call `agrag_check_citations` with the user's question and the whole draft.

Use `agrag_navigate_document_tree` to read the passages around a hit. Use `agrag_entity_search` and `agrag_explore_relationships` for named people, places and organizations. Use `agrag_search_themes` for questions that span many documents. Its themes reflect the last community run.

Use the returned `answer_markdown` as your answer. If `problems` lists a citation, follow its repair step and check the revised draft. Read `summary` for the answer status, uncited sentences and source details.

References:

- `references/citations.md` explains the citation verdicts and format.
