"""Entity resolution public API."""

from agrag.ingestion.resolve.candidate_source import (
    GraphCandidateSource,
    PersistedCandidateSource,
)
from agrag.ingestion.resolve.exact_groups import exact_resolution_groups
from agrag.ingestion.resolve.resolution import (
    BUILTIN_RELATION_TYPES,
    BatchResolution,
    find_exact_matches,
    resolve_batch,
)
from agrag.ingestion.resolve.resolver import (
    CandidateSource,
    Comparator,
    ComparisonResult,
    ComparisonVerdict,
    ExactMatch,
    FuzzyMatch,
    ResolutionGroup,
    ResolutionResult,
    ResolvedMatch,
    Resolver,
)


__all__ = [
    "BUILTIN_RELATION_TYPES",
    "BatchResolution",
    "find_exact_matches",
    "resolve_batch",
    "CandidateSource",
    "Comparator",
    "ComparisonResult",
    "ComparisonVerdict",
    "ExactMatch",
    "FuzzyMatch",
    "GraphCandidateSource",
    "PersistedCandidateSource",
    "ResolvedMatch",
    "ResolutionGroup",
    "ResolutionResult",
    "Resolver",
    "exact_resolution_groups",
]
