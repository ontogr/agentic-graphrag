"""Tests for converting a typed extraction reply into a schema-checked result."""

import hashlib
from collections import Counter
from uuid import uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction_reply import (
    ExtractionReply,
    ReplyEntity,
    ReplyRelation,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.common.data_models.provenance import TextProvenance
from agrag.ingestion.extract import convert_reply


_SCHEMA = GraphSchema(
    name="reply-test",
    version="1",
    entities=[
        EntityType(label="Person", description="A person."),
        EntityType(label="Organization", description="An organization."),
    ],
    relations=[
        RelationType(
            label="WORKS_AT",
            description="A person works at an organization.",
            patterns=[("Organization", "Person")],
        )
    ],
)


def _chunk(text: str) -> Chunk:
    """Build a minimal chunk with the given text."""
    return Chunk(
        id=uuid4(),
        document_node_id=uuid4(),
        text=text,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        provenance=TextProvenance(char_start=0, char_end=len(text)),
    )


class TestConvertReply:
    """Check that every reply item is either kept or counted once."""

    def test_proposed_entity_in_text_becomes_an_unscored_candidate(self) -> None:
        """A valid proposal with a grounded name is saved with no confidence."""
        chunk = _chunk("Alice works at Acme. Acme sells Widget.")

        result = convert_reply(
            ExtractionReply(
                entities=[ReplyEntity(label="Person", text="Alice")],
                proposed_entities=[ReplyEntity(label="Product", text="Widget")],
            ),
            chunk,
            _SCHEMA,
        )

        assert [entity.label for entity in result.entities] == ["Person"]
        [candidate] = result.candidates
        assert (candidate.kind, candidate.label, candidate.text) == (
            "entity",
            "Product",
            "Widget",
        )
        assert candidate.reason == "proposed_type"
        assert candidate.confidence is None
        assert candidate.chunk_id == chunk.id
        assert result.dropped == []

    def test_rejected_pair_is_saved_and_counted(self) -> None:
        """A declared relation with a reversed endpoint pair becomes a candidate."""
        chunk = _chunk("Alice works at Acme.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Alice"),
                    ReplyEntity(label="Organization", text="Acme"),
                ],
                relations=[
                    ReplyRelation(
                        label="WORKS_AT",
                        source_text="Alice",
                        target_text="Acme",
                    )
                ],
            ),
            chunk,
            _SCHEMA,
        )

        assert result.relations == []
        [candidate] = result.candidates
        assert (candidate.kind, candidate.label, candidate.reason) == (
            "relation",
            "WORKS_AT",
            "off_pattern",
        )
        assert (candidate.source_label, candidate.target_label) == (
            "Person",
            "Organization",
        )
        assert candidate.confidence is None
        assert [(item.kind, item.reason, item.count) for item in result.dropped] == [
            ("relation", "off_pattern", 1)
        ]

    def test_names_that_differ_only_in_case_keep_both_relations(self) -> None:
        """Two entities spelled alike each keep their own relation."""
        schema = GraphSchema(
            name="colors",
            version="1",
            entities=[
                EntityType(label="Person", description="A person."),
                EntityType(label="Plant", description="A plant."),
                EntityType(label="Color", description="A color."),
            ],
            relations=[
                RelationType(
                    label="HAS_COLOR",
                    description="Something has a color.",
                    patterns=[("Person", "Color"), ("Plant", "Color")],
                )
            ],
        )
        chunk = _chunk("Rose wore red. The rose is red.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Rose"),
                    ReplyEntity(label="Plant", text="rose"),
                    ReplyEntity(label="Color", text="red"),
                ],
                relations=[
                    ReplyRelation(
                        label="HAS_COLOR", source_text=name, target_text="red"
                    )
                    for name in ("Rose", "rose", "ROSE")
                ],
            ),
            chunk,
            schema,
        )

        assert sorted(
            result.entities[relation.source_index].label
            for relation in result.relations
        ) == ["Person", "Plant"]
        assert result.candidates == []
        assert result.dropped == []

    def test_one_rejected_pair_in_two_spellings_is_one_candidate(self) -> None:
        """Spellings of the same rejected pair are saved and counted once."""
        chunk = _chunk("Alice works at Acme.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Alice"),
                    ReplyEntity(label="Organization", text="Acme"),
                ],
                relations=[
                    ReplyRelation(
                        label="WORKS_AT", source_text=name, target_text="Acme"
                    )
                    for name in ("Alice", "alice")
                ],
            ),
            chunk,
            _SCHEMA,
        )

        [candidate] = result.candidates
        assert candidate.source_text == "Alice"
        assert [(item.reason, item.count) for item in result.dropped] == [
            ("off_pattern", 1)
        ]

    def test_invalid_and_unlocated_proposals_are_counted_not_saved(self) -> None:
        """Reserved, declared and absent proposal names produce drop counts."""
        chunk = _chunk("Alice works at Acme.")

        result = convert_reply(
            ExtractionReply(
                proposed_entities=[
                    ReplyEntity(label="Document", text="Alice"),
                    ReplyEntity(label="Person", text="Alice"),
                    ReplyEntity(label="Gadget", text="Missing"),
                ]
            ),
            chunk,
            _SCHEMA,
        )

        assert result.candidates == []
        counts: Counter[str] = Counter()
        for item in result.dropped:
            counts[item.reason] += item.count
        assert counts == {"invalid_label": 2, "not_in_text": 1}

    def test_missing_proposal_lists_are_empty(self) -> None:
        """A reply with only known lists converts without proposal fields."""
        chunk = _chunk("Alice works at Acme.")

        reply = ExtractionReply.model_validate(
            {
                "entities": [{"label": "Person", "text": "Alice"}],
                "relations": [],
            }
        )

        result = convert_reply(reply, chunk, _SCHEMA)

        assert [entity.label for entity in result.entities] == ["Person"]
        assert result.candidates == []
        assert result.dropped == []
