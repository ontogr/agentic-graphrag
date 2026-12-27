"""Tests for resolved-entity data models."""

from uuid import uuid4

from agrag.common.data_models.resolved_entity import ResolvedEntity


class TestResolvedEntity:
    """ResolvedEntity writes its merged name, label, and members to the graph."""

    def test_to_node_record_carries_name_label_and_members(self) -> None:
        """The node record keeps the identity of the cluster it stores."""
        first, second = uuid4(), uuid4()
        entity = ResolvedEntity(
            id=uuid4(),
            label="Person",
            name="Ada Lovelace",
            properties={"title": "Countess"},
            member_ids=[first, second],
        )

        record = entity.to_node_record()

        assert record.labels == ["ResolvedEntity"]
        assert record.properties["name"] == "Ada Lovelace"
        assert record.properties["label"] == "Person"
        assert record.properties["title"] == "Countess"
        assert record.properties["member_ids"] == [str(first), str(second)]
