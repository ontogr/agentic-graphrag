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
        ref: A short label unique in the reply, used to point relations at this
            entity when its name is shared with another entity.
        is_source_document: Whether the entity names the passage's own document.
        aliases: Other names the passage says this entity is called by, or an
            empty list when the model gave none.
    """

    label: str = ""
    text: str = ""
    description: str = ""
    properties: dict[str, object] = Field(default_factory=dict)
    ref: str = ""
    is_source_document: bool = False
    aliases: list[str] = Field(default_factory=list)


class ReplyRelation(BaseModel):
    """One relation whose endpoints are named by their surface text.

    Attributes:
        label: The relation type the model chose, or "" when it gave none.
        source_text: The source endpoint's surface form, or "" when it gave none.
        target_text: The target endpoint's surface form, or "" when it gave none.
        source_ref: The ref of the source entity, or "" when it gave none.
        target_ref: The ref of the target entity, or "" when it gave none.
        quote: The words of the passage that state the relation, or "" when it
            gave none.
    """

    label: str = ""
    source_text: str = ""
    target_text: str = ""
    source_ref: str = ""
    target_ref: str = ""
    quote: str = ""


class ReplyClaim(BaseModel):
    """One claim a model reported, before its sentences and refs are checked.

    Attributes:
        text: The claim as the model worded it, or "" when it gave none.
        sentences: The 1-based numbers of the passage sentences the model cited.
            A number outside the passage refuses the claim.
        about: The refs of the entities the claim is about. A blank ref refuses
            the claim.
        holder: The ref of the entity that says, believes, plans or attempts the
            claim, "" when there is none, or None when it was not text.
        polarity: The polarity the model gave, "" when absent, or None when it
            was not text.
        modality: The modality the model gave, "" when absent, or None when it
            was not text.
    """

    text: str = ""
    sentences: list[int] = Field(default_factory=list)
    about: list[str] = Field(default_factory=list)
    holder: str | None = ""
    polarity: str | None = ""
    modality: str | None = ""


class ExtractionReply(BaseModel):
    """The full reply to one extraction call.

    Attributes:
        entities: The entities the model reported.
        relations: The relations the model reported.
        claims: The claims the model reported.
    """

    entities: list[ReplyEntity] = Field(default_factory=list)
    relations: list[ReplyRelation] = Field(default_factory=list)
    claims: list[ReplyClaim] = Field(default_factory=list)
