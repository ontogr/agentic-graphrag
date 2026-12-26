"""Descriptions served to MCP clients for evidence tools."""

FETCH_EVIDENCE = (
    "Read the stored agrag passages behind evidence ids, with the source lines, "
    "publication date and document metadata when available. Missing ids and "
    "ids outside scope both return unavailable. "
    "Next: agrag_check_citations with the original question and complete draft."
)
CHECK_CITATIONS = (
    "Check a draft against the agrag passages fetched in this session. Pass "
    "the user's original question and the draft with bracketed evidence ids. "
    "The reply includes the rendered answer, numbered sources and uncited "
    "sentences, or citation problems to fix. "
    "Next: agrag_fetch_evidence for any citation marked not_fetched."
)
GET_SCHEMA = (
    "Read the stored agrag schema, including entity types, relation types "
    "and allowed pairs. Export it as canonical JSON, JSON Schema, JSON-LD, "
    "or SHACL Turtle."
)
SEARCH_THEMES = (
    "Find themes in the configured documents: clusters of related entities "
    "found by community detection, each with the passages that mention its "
    "member entities. A score orders themes and is not a confidence. "
    "Membership comes from the last community detection run; documents added "
    "after that run are absent, and hidden or out-of-scope passages are "
    "filtered out. Use this tool for broad questions that span many "
    "documents. Pass the evidence ids of the passages you use to "
    "agrag_fetch_evidence."
)
