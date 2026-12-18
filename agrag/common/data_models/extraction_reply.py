"""The typed reply one extraction call can return."""

from pydantic import BaseModel, Field


class ReplyEntity(BaseModel):
    """One entity a model reported, with the text it found.

    Attributes:
        label: The entity type the model chose, or "" when it gave none.
        text: The surface form the model reported, or "" when it gave none.
        description: One sentence about the entity, or "" when the model gave
            none.
        properties: Property values keyed by name, when the model supplies them.
        is_source_document: Whether the entity names the passage's own document.
    """

    label: str = ""
    text: str = ""
    description: str = ""
    properties: dict[str, object] = Field(default_factory=dict)
    is_source_document: bool = False


class ReplyRelation(BaseModel):
    """One relation whose endpoints are named by their surface text.

    Attributes:
        label: The relation type the model chose, or "" when it gave none.
        source_text: The source endpoint's surface form, or "" when it gave none.
        target_text: The target endpoint's surface form, or "" when it gave none.
        quote: The words of the passage that state the relation, or "" when it
            gave none.
    """

    label: str = ""
    source_text: str = ""
    target_text: str = ""
    quote: str = ""


class ExtractionReply(BaseModel):
    """The full reply to one extraction call.

    Attributes:
        entities: The entities the model reported.
        relations: The relations the model reported.
    """

    entities: list[ReplyEntity] = Field(default_factory=list)
    relations: list[ReplyRelation] = Field(default_factory=list)
