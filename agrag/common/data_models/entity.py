"""A permanent graph node for one name in one passage."""

from collections.abc import Sequence
from uuid import UUID

from pydantic import Field

from agrag.common.data_models.data_point import DataPoint
from agrag.common.data_models.graph_record import NodeRecord
from agrag.common.text import normalize_text


def leaf_label_of_merge_key(merge_key: str) -> str:
    """Return the label that prefixes a merge key, the entity's own type.

    Args:
        merge_key: A stored merge key as built by ``raw_entity_key``.

    Returns:
        The leaf label before the first colon.
    """
    return merge_key.partition(":")[0]


def name_key(label: str, name: str) -> str:
    """Return the label and normalized name, without a passage or occurrence.

    Args:
        label: The entity's type label.
        name: The name as written in the passage. It is normalized here.

    Returns:
        The part of the raw key that names the thing, shared by every passage.
    """
    return f"{label}:{normalize_text(name)}"


def raw_entity_key(
    label: str,
    name: str,
    chunk_id: UUID | None,
    occurrence: int = 1,
    *,
    extraction_id: str | None = None,
) -> str:
    """Return the key of one name in one extraction of one passage.

    The key is the label, the normalized name and the passage id, so equal
    names in different passages have different keys. The extraction id
    separates two replies for the same passage, so a re-extraction gets
    new keys. The n-th entity of one label and name in a reply gets ``#n``
    at the end. Without a passage the key is the label and the normalized
    name only.

    Args:
        label: The entity's type label.
        name: The name as written in the passage. It is normalized here.
        chunk_id: The passage the name comes from, or None.
        occurrence: Which entity of this label and name in the reply this is.
        extraction_id: The id of the reply the name comes from, or None.

    Returns:
        The merge key of the raw entity.
    """
    key = name_key(label, name)
    if chunk_id is None:
        return key
    reply = "" if extraction_id is None else f"/{extraction_id}"
    suffix = "" if occurrence < 2 else f"#{occurrence}"
    return f"{key}@{chunk_id}{reply}{suffix}"


class Entity(DataPoint):
    """A permanent graph node for one name in one passage, never destroyed.

    Each Entity is one raw record: one name, in one passage. Same-name
    entities from different passages are never joined on write. Matches
    persist as MATCHES edges with a derived ResolvedEntity instead, so both
    raw records and their relationships survive resolution.

    Attributes:
        label: The EntityType label this entity was resolved as.
        name: The canonical resolved surface form. It is field-resolved the
            same way any property is, but it stays as its own field rather
            than inside properties, since every entity has one regardless of
            EntityType.properties schema. It is what gets embedded
            (embedding_text).
        properties: Field-resolved property values, keyed by the schema
            declared property names (for example "dosage" or "description",
            whatever EntityType.properties for this label declares). Never
            holds name.
        embedding: The entity's dense vector, once populated by the storage
            stage. None before that point.
        merge_count: The total number of source mentions this entity's data
            was assembled from. Starts at 1.
        source_chunk_ids: Ids of every Chunk a mention contributing to this
            entity's data came from. Each also backs one MENTIONED_IN edge
            from that Chunk to this Entity.
        occurrence: Which entity of this label and name in its reply this is.
            The first is 1, so its raw key has no suffix.
        extracted_aliases: Other names the passage gives this entity, as the
            extraction found them in the passage. Not part of the schema.
        extraction_id: The id of the extraction reply this entity came from,
            or None when it did not come from a reply.
    """

    label: str
    name: str
    properties: dict[str, object] = Field(default_factory=dict)
    embedding: list[float] | None = None
    merge_count: int = 1
    source_chunk_ids: list[UUID] = Field(default_factory=list)
    occurrence: int = 1
    extracted_aliases: list[str] = Field(default_factory=list)
    extraction_id: str | None = None

    @property
    def embedding_text(self) -> str:
        """Return the text this entity's embedding is computed from.

        Name alone, or name plus a "description" property when the schema
        declares one. Decided once, here, so every embedding call site
        (resolution's future embedding tier, storage-stage population,
        Graph.consolidate()) embeds the same text for the same entity.
        """
        description = self.properties.get("description")
        if description:
            return f"{self.name}: {description}"
        return self.name

    @property
    def merge_key(self) -> str:
        """Return this entity's exact-match lookup key.

        The key is built by ``raw_entity_key`` from the label, the normalized
        name and the first passage of the entity. A derived value, not stored
        redundantly anywhere else on this model.
        """
        return raw_entity_key(
            self.label,
            self.name,
            self.source_chunk_ids[0] if self.source_chunk_ids else None,
            self.occurrence,
            extraction_id=self.extraction_id,
        )

    def to_node_record(self, *, ancestor_labels: Sequence[str] = ()) -> NodeRecord:
        """Return this entity as a GraphStore write record.

        Name, merge_key, name_key, merge_count, occurrence, source_chunk_ids,
        extracted_aliases and alias_keys are flattened into properties as plain
        JSON-safe values. GraphStore has no reason to know these fields are
        special.

        Args:
            ancestor_labels: Labels of this entity's parent types, nearest
                first. They follow the entity's own label, so a query on a
                parent label also finds the node. Empty for a root type.

        Returns:
            A NodeRecord whose labels are the entity's own label followed by
            ``ancestor_labels``.
        """
        properties: dict[str, object] = {
            **self.properties,
            "name": self.name,
            "merge_key": self.merge_key,
            "name_key": name_key(self.label, self.name),
            "merge_count": self.merge_count,
            "occurrence": self.occurrence,
            "extracted_aliases": self.extracted_aliases,
            "alias_keys": [
                name_key(self.label, alias) for alias in self.extracted_aliases
            ],
            "extraction_id": self.extraction_id,
            "source_chunk_ids": [str(chunk_id) for chunk_id in self.source_chunk_ids],
            "created_at": self.created_at.isoformat(),
        }
        if self.embedding is not None:
            properties["embedding"] = self.embedding
        return NodeRecord(
            id=self.id,
            labels=[self.label, *ancestor_labels],
            properties=properties,
        )
