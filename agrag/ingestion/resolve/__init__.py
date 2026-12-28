"""Entity resolution public API."""

from agrag.ingestion.resolve.candidate_source import GraphCandidateSource
from agrag.ingestion.resolve.exact_groups import (
    ResolutionGroup,
    exact_resolution_groups,
)
from agrag.ingestion.resolve.resolution import (
    BUILTIN_RELATION_TYPES,
    BatchResolution,
    find_exact_matches,
    resolve_batch,
)


__all__ = [
    "BUILTIN_RELATION_TYPES",
    "BatchResolution",
    "find_exact_matches",
    "resolve_batch",
    "GraphCandidateSource",
    "ResolutionGroup",
    "exact_resolution_groups",
]
