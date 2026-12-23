"""Descriptions served to MCP clients for evidence tools."""

from agrag.evidence.contract import SEARCH_THEMES as _THEME_DESCRIPTION


SEARCH_EVIDENCE = (
    "Search agrag passages from the latest ingest of each document by keyword, "
    "meaning, or both. Each hit includes an evidence id, the whole passage text, "
    "heading path, publication date and source lines when known. Scores order "
    "hits. When has_more is true, more matching passages rank after these hits: "
    "pass next_cursor as cursor with the same query and mode to read on. "
    "coverage is exhausted when every index ran out of candidates, ceiling when "
    "an index reached the candidate maximum, interrupted when part of the search "
    "failed, and unknown when no index was read. "
    "A search with no hits does not prove that a passage is absent. "
    "Next: agrag_fetch_evidence for passages you will rely on."
)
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
ENTITY_SEARCH = (
    "Find agrag entities whose names or meanings match the query. Each hit "
    "can include supporting passages. Entities joined by a match come back as "
    "one hit, with their other names. Scores order hits. "
    "Next: agrag_explore_relationships to read the relations around an entity."
)
EXPLORE_RELATIONSHIPS = (
    "Read agrag relations around one entity. Matched entities are read as one, "
    "so a member id and the resolved entity give the same result. The default "
    "depth is one step. "
    "Set depth to two to include relations one step farther away. A relation "
    "with supporting passages is an assertion. A path without passages is a "
    "connection. Next: agrag_fetch_evidence for passages on assertions you use."
)
NAVIGATE_DOCUMENT_TREE = (
    "Read agrag passages near an evidence id within the same document version. "
    "Use the relation argument to choose nearby passages, sections or table rows. "
    "Next: agrag_fetch_evidence for passages you will quote or cite."
)
GET_SCHEMA = (
    "Read the stored agrag schema, including entity types, relation types "
    "and allowed pairs. Export it as canonical JSON, JSON Schema, JSON-LD, "
    "or SHACL Turtle. Next: agrag_entity_search with labels from the schema."
)
SEARCH_THEMES = (
    _THEME_DESCRIPTION.replace("search_evidence", "agrag_search_evidence")
    .replace("entity_search", "agrag_entity_search")
    .replace("fetch_evidence", "agrag_fetch_evidence")
)
