"""The typed reply one extraction call can return."""

from pydantic import BaseModel, Field


class ReplyEntity(BaseModel):
    """One entity a model reported, with the text it found.

    Attributes:
        label: The entity type the model chose.
        text: The surface form the model reported.
        properties: Property values keyed by name, when the model supplies them.
    """

    label: str
    text: str
    properties: dict[str, object] = Field(default_factory=dict)


class ReplyRelation(BaseModel):
    """One relation whose endpoints are named by their surface text.

    Attributes:
        label: The relation type the model chose.
        source_text: The source endpoint's surface form.
        target_text: The target endpoint's surface form.
    """

    label: str
    source_text: str
    target_text: str


class ExtractionReply(BaseModel):
    """The full reply to one extraction call.

    Proposal lists hold items whose type the schema does not declare. A reply
    that omits them is valid and carries no proposals.

    Attributes:
        entities: Items with declared entity types.
        relations: Items with declared relation types.
        proposed_entities: Items with undeclared entity types.
        proposed_relations: Items with undeclared relation types.
    """

    entities: list[ReplyEntity] = Field(default_factory=list)
    relations: list[ReplyRelation] = Field(default_factory=list)
    proposed_entities: list[ReplyEntity] = Field(default_factory=list)
    proposed_relations: list[ReplyRelation] = Field(default_factory=list)
