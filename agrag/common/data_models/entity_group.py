"""The matched entities that stand for one thing, and the name they are shown by."""

from collections import Counter
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class GroupMember(BaseModel):
    """One entity of a group.

    Attributes:
        id: The entity id.
        name: The entity name.
        passage_count: The passages that mention the entity, which ranks its name.
    """

    id: UUID
    name: str
    passage_count: int = 0


class EntityGroup(BaseModel):
    """Entities that matches join into one thing. A lone entity is a group of one.

    Each member is one name in one passage, so the same name can appear on several
    members. The order ranks a name by the passages of all members with that name.

    Attributes:
        members: The entities, the shown one first: most passages of its name, then
            the longer name, then the most passages of the member, then the lower id.
    """

    members: list[GroupMember] = Field(min_length=1)

    @field_validator("members")
    @classmethod
    def _order(cls, members: list[GroupMember]) -> list[GroupMember]:
        passages_by_name = Counter[str]()
        for member in members:
            passages_by_name[member.name] += member.passage_count
        return sorted(
            members,
            key=lambda member: (
                -passages_by_name[member.name],
                -len(member.name),
                -member.passage_count,
                str(member.id),
            ),
        )

    @property
    def shown_id(self) -> UUID:
        """The member id that stands for the group."""
        return self.members[0].id

    @property
    def shown_name(self) -> str:
        """The name the group is shown by."""
        return self.members[0].name

    @property
    def member_ids(self) -> list[UUID]:
        """The ids of all members, the shown one first."""
        return [member.id for member in self.members]

    @property
    def other_names(self) -> list[str]:
        """The distinct member names other than the shown one."""
        names = dict.fromkeys(member.name for member in self.members)
        names.pop(self.shown_name)
        return list(names)
