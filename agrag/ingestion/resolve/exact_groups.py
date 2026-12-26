"""Exact-name grouping for permanent raw entity records."""

from collections import defaultdict

from pydantic import BaseModel

from agrag.common.data_models.entity import Entity, raw_entity_key
from agrag.common.data_models.extraction import ExtractedEntity


class ResolutionGroup(BaseModel):
    """One set of ExtractedEntity indices that are the same entity.

    Attributes:
        entity_indices: Indices into the mention list the grouping read.
            A group of one means no other mention joins that entity.
    """

    entity_indices: list[int]


def exact_resolution_groups(
    mentions: list[ExtractedEntity], exact_matches: dict[int, Entity]
) -> list[ResolutionGroup]:
    """Group mentions that share one raw entity.

    A mention with a persisted exact match joins every other mention that
    resolves to the same raw Entity. Other mentions join only when their
    labels, normalized names and passages match. Mentions of the same name in
    different passages stay apart until matches join them.
    """
    by_identity: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, mention in enumerate(mentions):
        existing = exact_matches.get(index)
        identity = (
            ("entity", str(existing.id))
            if existing is not None
            else (
                "name",
                raw_entity_key(
                    mention.label,
                    mention.text,
                    mention.chunk_id,
                    mention.occurrence,
                    extraction_id=mention.extraction_id,
                ),
            )
        )
        by_identity[identity].append(index)
    return [
        ResolutionGroup(entity_indices=indices)
        for _, indices in sorted(by_identity.items(), key=lambda item: item[1][0])
    ]
