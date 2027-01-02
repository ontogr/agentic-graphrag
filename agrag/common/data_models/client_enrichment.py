"""Models shared by the client match and report work kinds."""

from enum import StrEnum
from typing import NotRequired, TypedDict

from agrag.common.data_models.stage_failure import StageFailure


class EnrichmentKind(StrEnum):
    """The client work kinds that enrich stored graph state."""

    MATCH_VERIFICATION = "match_verification"
    COMMUNITY_REPORT = "community_report"


class PendingItem(TypedDict):
    """One item a client may return a result for."""

    item_id: str
    content_version: str
    input: dict[str, object]


class ItemStatus(StrEnum):
    """What happened when a client result was applied."""

    APPLIED = "applied"
    UNCHANGED = "unchanged"
    STALE = "stale"
    NOT_FOUND = "not_found"
    FAILED = "failed"


class ItemOutcome(TypedDict):
    """The durable result of applying one client work result.

    The ``failures`` key is set for community reports. It lists the steps after
    the saved result that failed, such as the external vector copy.
    """

    item_id: str
    status: ItemStatus
    error: str
    failures: NotRequired[list[StageFailure]]
