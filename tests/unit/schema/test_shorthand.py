"""Tests for the shorthand forms that load_schema reads."""

import pytest

from agrag.common.data_models.graph_schema import GraphSchema, PropertySpec
from agrag.schema import SchemaIssue, SchemaLoadError, load_schema


def _patterns(schema: GraphSchema) -> dict[str, list[tuple[str, str]]]:
    """Return the endpoint pairs of each relation, in schema order."""
    return {
        relation.label: [(source, target) for source, target in relation.patterns]
        for relation in schema.relations
    }


def _issue(source: object) -> SchemaIssue:
    """Load a bad source and return its first issue."""
    with pytest.raises(SchemaLoadError) as caught:
        load_schema(source)
    return caught.value.issues[0]


class TestReadEntities:
    """Every entity and property shorthand loads to the same model."""

    def test_label_to_description_map(self):
        """A label-to-description map keeps the key as the label."""
        schema = load_schema({"entities": {"Vendor": "A seller.", "Buyer": None}})

        assert [(e.label, e.description) for e in schema.entities] == [
            ("Vendor", "A seller."),
            ("Buyer", ""),
        ]

    def test_label_to_object_map_and_string_parent(self):
        """A single string parent is read as a one-item list."""
        schema = load_schema(
            {
                "entities": {
                    "Organization": None,
                    "Vendor": {"parents": "Organization"},
                }
            }
        )

        assert schema.entities[1].parents == ["Organization"]

    @pytest.mark.parametrize(
        ("properties", "name", "spec"),
        [
            (["email"], "email", PropertySpec(type="string")),
            ({"born": "integer"}, "born", PropertySpec(type="integer")),
            ({"email": None}, "email", PropertySpec(type="string")),
            (
                {"status": {"type": "string", "required": True, "enum": ["a"]}},
                "status",
                PropertySpec(type="string", required=True, enum=["a"]),
            ),
            (
                [{"name": "born", "type": "integer"}],
                "born",
                PropertySpec(type="integer"),
            ),
        ],
    )
    def test_every_property_form_loads(self, properties, name, spec):
        """Each property shorthand loads as the same property model."""
        schema = load_schema(
            {"entities": [{"label": "Person", "properties": properties}]}
        )

        assert schema.entities[0].properties == {name: spec}

    @pytest.mark.parametrize(
        ("source", "path", "fragment"),
        [
            pytest.param(
                {"entities": {"Vendor": {"label": "Seller"}}},
                "entities.Vendor.label",
                "differs from its key 'Vendor'",
                id="label-differs-from-key",
            ),
            pytest.param(
                {"entities": [{"label": "A", "parnts": ["B"]}]},
                "entities[0].parnts",
                "Did you mean 'parents'",
                id="misspelled-key",
            ),
            pytest.param(
                {"entities": [{"label": "A", "subtypes": ["B"]}]},
                "entities[0].subtypes",
                "Set 'parents' on each child type",
                id="removed-subtypes-key",
            ),
            pytest.param(
                {"entities": [{"label": "A", "threshold": 0.6}]},
                "entities[0].threshold",
                "ExtractionSettings",
                id="extraction-setting",
            ),
            pytest.param({"entities": 5}, "entities", "got int", id="wrong-container"),
        ],
    )
    def test_bad_entity_input_names_its_path(self, source, path, fragment):
        """A bad entity item reports where it is and what to change."""
        issue = _issue(source)

        assert issue.path == path
        assert fragment in issue.message


class TestReadRelations:
    """Every relation shorthand loads to the same model."""

    @pytest.mark.parametrize(
        ("relation", "pairs"),
        [
            pytest.param("A-R->B", [("A", "B")], id="arrow"),
            pytest.param(" A - R -> B ", [("A", "B")], id="spaces"),
            pytest.param(
                "A|B-R->C|D",
                [("A", "C"), ("A", "D"), ("B", "C"), ("B", "D")],
                id="alternatives",
            ),
            pytest.param(("A", "R", "B"), [("A", "B")], id="triple"),
            pytest.param(
                {"label": "R", "patterns": ["A|B->C"]},
                [("A", "C"), ("B", "C")],
                id="object",
            ),
        ],
    )
    def test_relation_item_forms(self, relation, pairs):
        """A string, triple or object gives the label and its endpoint pairs."""
        schema = load_schema(
            {"entities": ["A", "B", "C", "D"], "relations": [relation]}
        )

        assert _patterns(schema) == {"R": pairs}

    def test_native_list_holds_labels_strings_and_triples(self):
        """Relations in a native list are read in source order."""
        schema = load_schema(["A", "B", "A-R->B", ("B", "S", "A")])

        assert _patterns(schema) == {"R": [("A", "B")], "S": [("B", "A")]}

    def test_same_label_strings_merge_patterns(self):
        """Strings with one label merge into a single relation."""
        schema = load_schema(["A", "B", "C", "D", "A-R->B", "C-R->D", "A-R->B"])

        assert _patterns(schema) == {"R": [("A", "B"), ("C", "D")]}

    def test_label_to_pattern_map(self):
        """A label-to-pattern map names the relation and its pairs."""
        schema = load_schema({"entities": ["A", "B"], "relations": {"R": "A->B"}})

        assert _patterns(schema) == {"R": [("A", "B")]}

    @pytest.mark.parametrize(
        ("relation", "path", "fragment"),
        [
            pytest.param(
                "A R B", "relations[0]", "'A R B' as a relation", id="no-arrow"
            ),
            pytest.param("A->B", "relations[0]", "'A->B' as a relation", id="no-label"),
            pytest.param(
                "-X->", "relations[0]", "'-X->' as a relation", id="no-endpoints"
            ),
            pytest.param(
                "A--B", "relations[0]", "'A--B' as a relation", id="no-arrow-head"
            ),
            pytest.param(
                ("A", "works-for", "B"),
                "relations[0]",
                "letters, digits and underscores",
                id="bad-label",
            ),
            pytest.param(
                {"label": "R", "patterns": ["A"]},
                "relations[0].patterns[0]",
                "'A' as a pattern",
                id="bad-pattern",
            ),
        ],
    )
    def test_bad_relation_input_names_its_path(self, relation, path, fragment):
        """Text that is not a relation is rejected at its own path."""
        issue = _issue({"entities": ["A", "B"], "relations": [relation]})

        assert issue.path == path
        assert fragment in issue.message

    def test_native_list_rejects_other_items(self):
        """An item that is neither a label nor a relation is reported."""
        assert _issue(["A", 3]).path == "[1]"
