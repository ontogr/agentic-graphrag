"""Descriptions served to MCP clients for evidence tools."""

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
    "documents. Open the evidence ids of the passages you use with "
    "agrag_open."
)
