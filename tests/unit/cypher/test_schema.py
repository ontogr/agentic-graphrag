"""Tests for schema-level Cypher builders in agrag.cypher.schema.

Covers a regression for constraint-name collisions between a node label and a
relationship type that share a naming boundary (e.g. label "X_rel" versus
type "X"), fixed names for internal-label constraints, collision-free vector
index naming across label/property pairs that could otherwise clash, and
rejecting unsupported or unsafe input to vector_index_query (dot product is
unsupported, unsafe labels raise).
"""

import pytest

from agrag.common.data_models.vector_record import Distance
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.cypher.schema import (
    node_id_constraint_name,
    node_id_constraint_query,
    relation_id_constraint_query,
    vector_index_name,
    vector_index_query,
)


class TestConstraintNamesDoNotCollide:
    """Node and relationship constraint names never collide with each other.

    Regression guard: a plain ``f"{name}_id_unique"`` /
    ``f"{name}_rel_id_unique"`` join let a node label like ``"X_rel"`` and a
    relationship type ``"X"`` both produce ``"X_rel_id_unique"``, so the
    second ``CREATE CONSTRAINT ... IF NOT EXISTS`` would silently leave the
    relationship type unconstrained.
    """

    def test_node_and_relation_with_the_collision_shape_do_not_collide(self) -> None:
        """The exact reported shape: node label "X_rel", relationship type "X"."""
        node_query = node_id_constraint_query("X_rel")
        rel_query = relation_id_constraint_query("X")
        node_name = node_query.split()[2]
        rel_name = rel_query.split()[2]
        assert node_name != rel_name

    @pytest.mark.parametrize("name", ["Chunk", "X_rel", "rel_1_X"])
    def test_same_text_as_node_and_relation_type_does_not_collide(
        self, name: str
    ) -> None:
        """The same identifier used as both a label and a type stays disjoint."""
        node_query = node_id_constraint_query(name)
        rel_query = relation_id_constraint_query(name)
        node_name = node_query.split()[2]
        rel_name = rel_query.split()[2]
        assert node_name != rel_name


class TestInternalLabelConstraints:
    """The internal node labels have stable constraint names."""

    def test_identity_constraint_name_matches_the_stored_label(self) -> None:
        """The identity label uses the expected length-prefixed name."""
        assert node_id_constraint_name(NODE_IDENTITY_LABEL) == "node_5__Node_id_unique"


class TestVectorIndexName:
    """vector_index_name derives a collision-free name from label and property."""

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (("A_B", "C"), ("A", "B_C")),
            (("A", "B_C"), ("A_B", "C")),
            (("A_B_C", "D"), ("A", "B_C_D")),
        ],
    )
    def test_no_collision_across_underscore_placement(
        self, first: tuple[str, str], second: tuple[str, str]
    ) -> None:
        """Underscore placement alone must not make two names collide.

        A plain ``f"{label}_{property}_vector"`` join would let ``("A_B",
        "C")`` and ``("A", "B_C")`` collide on ``"A_B_C_vector"``, making
        ``ensure_vector_index`` reuse one index for two different label and
        property pairs and ``vector_search`` search the wrong nodes.
        """
        assert vector_index_name(*first) != vector_index_name(*second)


class TestVectorIndexQuery:
    """vector_index_query rejects unsupported distances and unsafe labels."""

    def test_rejects_dot_distance_for_vector_index(self) -> None:
        """Neo4j vector indexes have no dot-product function."""
        with pytest.raises(ValueError):
            vector_index_query("Chunk", "embedding", 4, Distance.DOT)

    def test_rejects_unsafe_label(self) -> None:
        """An unsafe label is rejected."""
        with pytest.raises(ValueError):
            vector_index_query("Bad Label", "embedding", 4, Distance.COSINE)
