"""Shared tool contract for the evidence reader, MCP tools and agent tools.

The module holds only constants, annotated argument types, and tool names and
description strings. Every surface that exposes an evidence tool imports its
names, argument bounds and descriptions from here, so the surfaces stay identical.
"""

from typing import Annotated, Literal

from pydantic import Field, ValidationError
from pydantic.v1.error_wrappers import ValidationError as V1ValidationError


DEFAULT_SEARCH_LIMIT = 10
MAX_SEARCH_LIMIT = 50
DEFAULT_SUPPORT_LIMIT = 3
MAX_SUPPORT_LIMIT = 10
DEFAULT_THEME_LIMIT = 5
MAX_THEME_LIMIT = 10
MAX_QUERY_CHARS = 1000
MAX_DEPTH = 2
MAX_EXPLORE_BOUND = 200
DEFAULT_MAX_NODES = 25
DEFAULT_MAX_EDGES = 50
DEFAULT_NAV_LIMIT = 10
DEFAULT_NAV_MAX_CHARS = 12000
MAX_NAV_MAX_CHARS = 20000
MAX_OTHER_NAMES = 10
# The shared reply size of the reader, in bytes of its text.
DEFAULT_REPLY_BYTES = 20000
DEFAULT_REQUEST_DEADLINE_SECONDS = 30.0

SearchTarget = Literal["graph", "entities", "relationships", "claims", "passages"]
ConnectionKind = Literal["entities", "relationships", "claims", "passages", "sources"]
SourceWindow = Literal["exact", "window", "passage", "previous", "next"]

GET_STARTED_TOOL = "agrag_get_started"
SEARCH_TOOL = "agrag_search"
OPEN_TOOL = "agrag_open"
LIST_NEIGHBORS_TOOL = "agrag_list_neighbors"
FIND_PATH_TOOL = "agrag_find_path"

GET_STARTED_DESCRIPTION = (
    "Get the guide and active schema. You may search alongside it. Finish a partial "
    "guide with its cursor. Reload if the server says the graph changed."
)
SEARCH_DESCRIPTION = (
    "Search entities, relationships and claims by default. Choose one target for more "
    "rows of that kind. Use passages to find original wording or fill a gap without a "
    "useful citation. Use within for one document."
)
OPEN_DESCRIPTION = (
    "Read known IDs together. E, R and C give full records. D lists passages. S gives "
    "cited words and P the passage. Use window for context around S. Check which items "
    "arrived."
)
LIST_NEIGHBORS_DESCRIPTION = (
    "Follow one step from known records. Use kind for claims, relationships, entities, "
    "sources or passages. Use relation for a schema label. Arrows retain their stored "
    "meaning."
)
FIND_PATH_DESCRIPTION = (
    "Find the shortest chains of stored relationships between two entities. Read each "
    "arrow as shown. A missing chain leaves claims and original sources to check."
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

Query = Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS)]
SupportLimit = Annotated[int, Field(ge=1, le=MAX_SUPPORT_LIMIT)]
ThemeLimit = Annotated[int, Field(ge=1, le=MAX_THEME_LIMIT)]

CursorArg = Annotated[
    str | None,
    Field(description="Continues an earlier reply of this tool. Give it alone."),
]
SearchQueryArg = Annotated[
    str | None,
    Field(max_length=MAX_QUERY_CHARS, description="Words, a name or an id."),
]
SearchTargetArg = Annotated[
    SearchTarget,
    Field(
        description=(
            "graph gives entities, relationships and claims. Any other value "
            "gives that kind only."
        )
    ),
]
WithinArg = Annotated[
    str | None, Field(description="A D id, to search only that document.")
]
OpenIdsArg = Annotated[
    list[str] | None, Field(description="Ids from any reply, or ev1: ids.")
]
OpenScopeArg = Annotated[
    SourceWindow | None,
    Field(
        description=(
            "For S and P only. window adds one sentence on each side of an S. "
            "passage gives the whole passage, previous and next the one beside "
            "it. Without it, S gives the cited words and P the whole passage."
        )
    ),
]
NeighborIdsArg = Annotated[list[str] | None, Field(description="Ids from any reply.")]
NeighborKindArg = Annotated[
    ConnectionKind | None,
    Field(description="List only this kind of linked record."),
]
NeighborRelationArg = Annotated[
    str | None,
    Field(description="List only relationships of this type, as TYPE."),
]
PathStartArg = Annotated[str | None, Field(description="The E id of one end.")]
PathEndArg = Annotated[str | None, Field(description="The E id of the other end.")]


def validation_message(exc: ValidationError | V1ValidationError) -> str:
    """Return one repair line per argument error for a failed tool input."""
    lines = [
        f"{error['loc'][0] if error['loc'] else 'input'}: {error['msg']}"
        for error in exc.errors()
    ]
    return "Invalid arguments. " + " ".join(lines)
