"""Entity resolution public API."""

from agrag.ingestion.resolve.candidate_source import (
    CandidateSource,
    GraphCandidateSource,
)
from agrag.ingestion.resolve.exact_groups import exact_resolution_groups
from agrag.ingestion.resolve.resolution import (
    BUILTIN_RELATION_TYPES,
    BatchResolution,
    find_exact_matches,
    resolve_batch,
)
from agrag.ingestion.resolve.resolver import (
    ResolutionGroup,
    ResolutionResult,
    ResolvedMatch,
)


__all__ = [
    "BUILTIN_RELATION_TYPES",
    "BatchResolution",
    "find_exact_matches",
    "resolve_batch",
    "CandidateSource",
    "GraphCandidateSource",
    "ResolvedMatch",
    "ResolutionGroup",
    "ResolutionResult",
    "exact_resolution_groups",
]
