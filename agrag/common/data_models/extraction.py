"""Pre-resolution entity and relation mentions produced by an Extractor."""

import hashlib
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from agrag.common.data_models.dropped import DroppedCount


class ExtractedEntity(BaseModel):
    """One entity mention found in a single Chunk.

    Not a graph node: this has no id and no canonical identity. Resolution decides
    which ExtractedEntity mentions refer to the same real-world thing.

    Attributes:
        chunk_id: The id of the Chunk this mention came from.
        label: The EntityType label this mention was extracted as.
        text: The mention's surface text.
        char_start: The start character offset within the chunk's text, or
            ``None`` when the mention comes from the title or file name.
        char_end: The end character offset within the chunk's text, or
            ``None`` when the mention comes from the title or file name.
            The offsets of a mention never include the whitespace around its text.
        confidence: The extractor's confidence in this mention, when the
            extractor reports one. The local extractor always sets it.
        properties: Property values this mention carries, keyed by property
            name. Empty for an extractor that only reports spans. The LLM
            extractor keeps only the keys that the schema declares for this
            mention's label.
        occurrence: Which entity of this label and name in the reply this is.
            The first is 1, and its raw key has no occurrence suffix.
        extracted_aliases: Other names the passage gives this mention, each
            found in the chunk text.
        extraction_id: The id of the settled extraction of the passage this
            mention belongs to. A mention built outside an extraction gets an
            id derived from its passage alone.
    """

    chunk_id: UUID
    label: str
    text: str
    char_start: int | None
    char_end: int | None
    confidence: float | None = None
    properties: dict[str, object] = Field(default_factory=dict)
    occurrence: int = 1
    extracted_aliases: list[str] = Field(default_factory=list)
    extraction_id: str | None = None

    @model_validator(mode="after")
    def _validate_span(self) -> "ExtractedEntity":
        """Reject negative offsets and reversed or zero-length spans."""
        if (self.char_start is None) != (self.char_end is None):
            raise ValueError("char_start and char_end must be set together")
        if self.char_start is None or self.char_end is None:
            return self
        if self.char_start < 0:
            raise ValueError(f"char_start must be >= 0, got {self.char_start}")
        if self.char_end <= self.char_start:
            raise ValueError(
                f"char_end ({self.char_end}) must be > char_start ({self.char_start})"
            )
        return self

    @model_validator(mode="after")
    def _default_extraction_id(self) -> "ExtractedEntity":
        """Give a mention that no reply produced the id of its passage alone."""
        if self.extraction_id is None:
            digest = hashlib.sha256(str(self.chunk_id).encode()).hexdigest()
            self.extraction_id = digest[:16]
        return self


class ExtractedRelation(BaseModel):
    """One relation mention between two ExtractedEntity mentions in one Chunk.

    Attributes:
        chunk_id: The id of the Chunk this mention came from.
        label: The RelationType label this mention was extracted as.
        source_index: Index of the source entity in the same ExtractionResult.entities.
        target_index: Index of the target entity in the same ExtractionResult.entities.
        confidence: The extractor's confidence in this mention, when available.
        extractors: The names of the extractors that found this mention, such
            as ``gliner`` or ``llm``. Empty when no extractor is named.
        quote: The words of the chunk that state the relation, or "" when no
            extractor gave words that the chunk holds.
    """

    chunk_id: UUID
    label: str
    source_index: int
    target_index: int
    confidence: float | None = None
    extractors: list[str] = Field(default_factory=list)
    quote: str = ""

    @model_validator(mode="after")
    def _validate_indices(self) -> "ExtractedRelation":
        """Reject negative indices. Bounds checking is deferred to ExtractionResult."""
        if self.source_index < 0:
            raise ValueError(f"source_index must be >= 0, got {self.source_index}")
        if self.target_index < 0:
            raise ValueError(f"target_index must be >= 0, got {self.target_index}")
        if self.source_index == self.target_index:
            raise ValueError("source_index and target_index must differ")
        return self


class ExtractionResult(BaseModel):
    """The entities and relations one Extractor call found in one Chunk.

    Attributes:
        entities: The mentions found, in extraction order.
        relations: The relation mentions found, referencing entities by index.
        extractor_name: Which Extractor produced this result. Set by the
            Extractor itself. Useful for provenance when the pipeline mixes
            extractors.
        needs_properties: Whether a kept entity has a type that declares
            properties. An extractor that cannot fill property values sets it
            so that a stronger extractor can read the chunk again.
        dropped: Items removed by the extractor or the schema check, counted by
            kind, label and reason.
    """

    entities: list[ExtractedEntity]
    relations: list[ExtractedRelation]
    extractor_name: str
    dropped: list[DroppedCount] = Field(default_factory=list)
    needs_properties: bool = False

    @model_validator(mode="after")
    def _validate_relation_bounds(self) -> "ExtractionResult":
        """Reject relations whose endpoints index outside the entity list."""
        entity_count = len(self.entities)
        for relation in self.relations:
            if relation.source_index >= entity_count:
                raise ValueError(
                    f"source_index {relation.source_index} >= entity count "
                    f"{entity_count}"
                )
            if relation.target_index >= entity_count:
                raise ValueError(
                    f"target_index {relation.target_index} >= entity count "
                    f"{entity_count}"
                )
        return self
