"""Counts of items discarded during extraction or merge."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


DroppedKind = Literal["entity", "relation", "property", "claim"]
DroppedReason = Literal[
    "off_pattern",
    "below_relation_cut",
    "unresolved_endpoint",
    "bad_ref",
    "ambiguous_endpoint",
    "entity_band",
    "property",
    "unmapped_endpoint",
    "merged_self_loop",
    "schema_validation",
    "not_in_text",
    "ungrounded_alias",
    "unknown_label",
    "missing_field",
    "bad_sentence",
    "bad_value",
    "missing_about",
    "dropped_entity",
    "escalation_rejected",
]
_DropKey = tuple[DroppedKind, str, DroppedReason]


class DroppedCount(BaseModel):
    """Count items removed by one rule for one label.

    Attributes:
        kind: Whether the item was an entity, relation, property or claim.
        label: The entity label, relation label or property key.
        reason: The rule that removed the item.
        count: The number of items removed.
        chunk_id: The source chunk when the count belongs to one extraction.
    """

    kind: DroppedKind
    label: str
    reason: DroppedReason
    count: int = Field(gt=0)
    chunk_id: UUID | None = None


class ExtractionReport(BaseModel):
    """Counts of extracted items saved or removed.

    The counts are of extracted items, not graph nodes or edges, and cannot
    include anything a model left out of its output.

    Attributes:
        entities_saved: Extracted entities that were kept.
        relations_saved: Extracted relations that were kept.
        entities_removed: Extracted entities that were dropped.
        relations_removed: Extracted relations that were dropped.
        removed_by_reason: Dropped counts by reason across every kind.
        top_removed_labels: The five labels with the most dropped entities and
            relations, most common first.
    """

    entities_saved: int
    relations_saved: int
    entities_removed: int
    relations_removed: int
    removed_by_reason: dict[DroppedReason, int]
    top_removed_labels: dict[str, int]

    @classmethod
    def build(
        cls,
        entities_saved: int,
        relations_saved: int,
        dropped: Sequence[DroppedCount],
    ) -> ExtractionReport:
        """Build a report from saved counts and dropped counts.

        Args:
            entities_saved: Extracted entities that were kept.
            relations_saved: Extracted relations that were kept.
            dropped: Counts removed during extraction and merge.

        Returns:
            The summarized report.
        """
        entities_removed = 0
        relations_removed = 0
        by_reason: Counter[DroppedReason] = Counter()
        by_label: Counter[str] = Counter()
        for item in dropped:
            by_reason[item.reason] += item.count
            if item.kind == "entity":
                entities_removed += item.count
            elif item.kind == "relation":
                relations_removed += item.count
            if item.kind in ("entity", "relation") and item.label.strip():
                by_label[item.label] += item.count
        ranked_labels = sorted(by_label.items(), key=lambda pair: (-pair[1], pair[0]))
        return cls(
            entities_saved=entities_saved,
            relations_saved=relations_saved,
            entities_removed=entities_removed,
            relations_removed=relations_removed,
            removed_by_reason=dict(by_reason),
            top_removed_labels=dict(ranked_labels[:5]),
        )


def _counts(counter: Counter[_DropKey]) -> list[DroppedCount]:
    """Turn a counter into a sorted list of counts."""
    return [
        DroppedCount(kind=kind, label=label, reason=reason, count=count)
        for (kind, label, reason), count in sorted(counter.items())
    ]


def sum_dropped(groups: Iterable[Sequence[DroppedCount]]) -> list[DroppedCount]:
    """Sum dropped counts from several groups."""
    counter: Counter[_DropKey] = Counter()
    for group in groups:
        for item in group:
            counter[(item.kind, item.label, item.reason)] += item.count
    return _counts(counter)
