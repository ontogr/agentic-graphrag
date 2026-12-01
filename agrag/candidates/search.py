"""Word search over pending and approved candidates."""

import re

from agrag.common.data_models.candidate import CandidateKind, CandidateRecord
from agrag.common.text import normalize_text
from agrag.cypher.candidate_search import search_candidates_query
from agrag.graphdb.base import GraphStore


async def search_candidates(
    graph_store: GraphStore,
    query: str,
    *,
    kind: CandidateKind | None = None,
    limit: int = 10,
    scope_ids: frozenset[str] | None = None,
) -> list[CandidateRecord]:
    """Find candidates that match any word in the query.

    Search matches ``label``, ``text``, ``source_text``, and ``target_text`` lexically.
    It excludes rejected candidates and ignores words shorter than three characters.

    Args:
        graph_store: The store that holds the candidates.
        query: The words to look for.
        kind: Only this kind. None searches every kind.
        limit: The most candidates to return.
        scope_ids: Document node ids whose evidence may be read. None allows
            every document.

    Returns:
        Candidates ranked by matching-word count, then frequency.
    """
    terms = sorted(
        {word for word in re.findall(r"\w+", normalize_text(query)) if len(word) > 2}
    )
    if not terms or limit < 1:
        return []
    params: dict[str, object] = {"terms": terms, "kind": kind, "limit": limit}
    if scope_ids is not None:
        params["scope_ids"] = sorted(scope_ids)
    rows = await graph_store.execute_read(
        search_candidates_query(scoped=scope_ids is not None), params
    )
    return [CandidateRecord.model_validate(row["candidate"]) for row in rows]
