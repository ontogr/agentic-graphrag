"""Tests for converting a typed extraction reply into a schema-checked result."""

import hashlib
from collections import Counter
from uuid import uuid4

import pytest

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
from agrag.ingestion._mentions import source_name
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

    def test_unknown_entity_label_is_counted(self) -> None:
        """An entity whose type the schema does not declare is dropped and counted."""
        chunk = _chunk("Alice works at Acme. Acme sells Widget.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Alice"),
                    ReplyEntity(label="Product", text="Widget"),
                ]
            ),
            chunk,
            _SCHEMA,
        )

        assert [entity.label for entity in result.entities] == ["Person"]
        assert [
            (item.kind, item.label, item.reason, item.count) for item in result.dropped
        ] == [("entity", "Product", "unknown_label", 1)]

    def test_rejected_pair_is_counted(self) -> None:
        """A declared relation with a reversed endpoint pair is counted."""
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
        assert result.dropped == []

    def test_one_rejected_pair_in_two_spellings_is_counted_once(self) -> None:
        """Spellings of the same rejected pair are counted once."""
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

        assert [(item.reason, item.count) for item in result.dropped] == [
            ("off_pattern", 1)
        ]

    def test_unknown_and_unlocated_entities_are_counted(self) -> None:
        """An undeclared label and an absent name each produce one count."""
        chunk = _chunk("Alice works at Acme.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Document", text="Alice"),
                    ReplyEntity(label="Person", text="Missing"),
                ]
            ),
            chunk,
            _SCHEMA,
        )

        counts: Counter[str] = Counter()
        for item in result.dropped:
            counts[item.reason] += item.count
        assert counts == {"unknown_label": 1, "not_in_text": 1}

    def test_missing_entity_fields_are_counted(self) -> None:
        """An entity with a blank name or label is counted, and the rest are kept."""
        chunk = _chunk("Alice works at Acme.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person"),
                    ReplyEntity(text="Alice"),
                    ReplyEntity(label="Person", text="Alice"),
                ]
            ),
            chunk,
            _SCHEMA,
        )

        assert [entity.text for entity in result.entities] == ["Alice"]
        assert [
            (item.kind, item.label, item.reason, item.count) for item in result.dropped
        ] == [
            ("entity", "", "unknown_label", 1),
            ("entity", "Person", "missing_field", 1),
        ]

    def test_missing_relation_fields_are_counted(self) -> None:
        """A relation with a blank endpoint or label is counted, the rest kept."""
        chunk = _chunk("Alice works at Acme.")

        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Alice"),
                    ReplyEntity(label="Organization", text="Acme"),
                ],
                relations=[
                    ReplyRelation(label="WORKS_AT", source_text="Alice"),
                    ReplyRelation(source_text="Alice", target_text="Acme"),
                    ReplyRelation(
                        label="WORKS_AT", source_text="Acme", target_text="Alice"
                    ),
                ],
            ),
            chunk,
            _SCHEMA,
        )

        assert [
            (relation.source_index, relation.target_index)
            for relation in result.relations
        ] == [(1, 0)]
        assert [
            (item.kind, item.label, item.reason, item.count) for item in result.dropped
        ] == [
            ("relation", "", "unknown_label", 1),
            ("relation", "WORKS_AT", "missing_field", 1),
        ]

    def test_reply_without_optional_lists_converts(self) -> None:
        """A reply with only the entity and relation lists converts."""
        chunk = _chunk("Alice works at Acme.")

        reply = ExtractionReply.model_validate(
            {
                "entities": [{"label": "Person", "text": "Alice"}],
                "relations": [],
            }
        )

        result = convert_reply(reply, chunk, _SCHEMA)

        assert [entity.label for entity in result.entities] == ["Person"]
        assert result.dropped == []

    def test_keeps_grounded_source_policy_without_a_chunk_span(self) -> None:
        """A marked title policy may anchor a relation without invented offsets."""
        schema = GraphSchema(
            name="policies",
            version="1",
            entities=[
                EntityType(label="Policy", description="A document."),
            ],
            relations=[
                RelationType(
                    label="SUPERSEDES",
                    description="A policy supersedes another policy.",
                    patterns=[("Policy", "Policy")],
                )
            ],
        )
        chunk = _chunk("This policy supersedes the previous staff manual.")
        reply = ExtractionReply(
            entities=[
                ReplyEntity(
                    label="Policy",
                    text="HR 12 employee handbook",
                    is_source_document=True,
                ),
                ReplyEntity(label="Policy", text="staff manual"),
            ],
            relations=[
                ReplyRelation(
                    label="SUPERSEDES",
                    source_text="HR 12 employee handbook",
                    target_text="staff manual",
                )
            ],
        )

        result = convert_reply(
            reply,
            chunk,
            schema,
            source_name=source_name("HR12 employee handbook.pdf", None, None),
        )

        assert [
            (entity.text, entity.char_start, entity.char_end)
            for entity in result.entities
        ] == [("HR 12 employee handbook", None, None), ("staff manual", 36, 48)]
        assert [
            (item.source_index, item.target_index) for item in result.relations
        ] == [(0, 1)]
        assert result.dropped == []

    @pytest.mark.parametrize(
        ("title", "name", "kept"),
        [
            ("Handbook 2", "HR 12 revision 2", True),
            ("Handbook 2", "HR 12 revision 3", False),
            (None, "HR 12", True),
            (None, "PDF", False),
            ("HR12.pdf", "PDF", False),
        ],
    )
    def test_source_numbers_and_file_extension(
        self, title: str | None, name: str, kept: bool
    ) -> None:
        """Numbers may come from either field, but extensions cannot ground names."""
        reply = ExtractionReply(
            entities=[
                ReplyEntity(label="Organization", text=name, is_source_document=True),
                ReplyEntity(label="Person", text="Jo"),
            ],
            relations=[
                ReplyRelation(label="WORKS_AT", source_text=name, target_text="Jo")
            ],
        )

        result = convert_reply(
            reply,
            _chunk("This group employs Jo."),
            _SCHEMA,
            source_name=source_name(title, "/private/HR12.pdf", "key"),
        )

        assert [entity.text for entity in result.entities] == (
            [name, "Jo"] if kept else ["Jo"]
        )

    def test_repeated_relation_keeps_the_quote_of_a_later_copy(self) -> None:
        """A relation repeated with a bad first quote keeps the real quote once."""
        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Mara Voss"),
                    ReplyEntity(label="Organization", text="Acme"),
                ],
                relations=[
                    ReplyRelation(
                        label="WORKS_AT",
                        source_text="Acme",
                        target_text="Mara Voss",
                        quote="Acme pays her",
                    ),
                    ReplyRelation(
                        label="WORKS_AT",
                        source_text="Acme",
                        target_text="Mara Voss",
                        quote="Mara Voss works at Acme",
                    ),
                ],
            ),
            _chunk("Mara Voss works at Acme."),
            _SCHEMA,
        )

        (relation,) = result.relations
        assert relation.quote == "Mara Voss works at Acme"
        assert result.dropped == []

    @pytest.mark.parametrize(
        "ref_first", [True, False], ids=["ref_first", "plain_first"]
    )
    def test_entry_without_ref_is_dropped_when_its_name_has_a_ref(
        self, ref_first: bool
    ) -> None:
        """An entry without a ref is dropped and counted, whichever comes first."""
        with_ref = ReplyEntity(label="Person", text="Mara Voss", ref="m1")
        without_ref = ReplyEntity(label="Person", text="Mara Voss")
        names = [with_ref, without_ref] if ref_first else [without_ref, with_ref]
        result = convert_reply(
            ExtractionReply(
                entities=[*names, ReplyEntity(label="Organization", text="Acme")],
                relations=[
                    ReplyRelation(
                        label="WORKS_AT", source_text="Acme", target_text="Mara Voss"
                    )
                ],
            ),
            _chunk("Mara Voss spoke. Mara Voss works at Acme."),
            _SCHEMA,
        )

        assert [entity.label for entity in result.entities] == [
            "Person",
            "Organization",
        ]
        assert len(result.relations) == 1
        assert [(item.kind, item.reason, item.count) for item in result.dropped] == [
            ("entity", "ambiguous_endpoint", 1)
        ]

    def test_unref_end_of_a_name_held_by_two_refs_is_ambiguous(self) -> None:
        """A relation end without a ref is refused when two ref'd entities share it."""
        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(label="Person", text="Mara Voss", ref="m1"),
                    ReplyEntity(label="Person", text="Mara Voss", ref="m2"),
                    ReplyEntity(label="Organization", text="Acme"),
                ],
                relations=[
                    ReplyRelation(
                        label="WORKS_AT", source_text="Acme", target_text="Mara Voss"
                    )
                ],
            ),
            _chunk("Mara Voss spoke. Mara Voss works at Acme."),
            _SCHEMA,
        )

        assert result.relations == []
        assert [(item.kind, item.reason, item.count) for item in result.dropped] == [
            ("relation", "ambiguous_endpoint", 1)
        ]

    def test_alias_that_the_passage_does_not_hold_is_dropped(self) -> None:
        """Only the aliases written in the passage are kept."""
        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(
                        label="Person", text="Mara Voss", aliases=["Ann Lee", "Ruth"]
                    )
                ]
            ),
            _chunk("Mara Voss, who called herself Ann Lee, spoke."),
            _SCHEMA,
        )

        assert result.entities[0].extracted_aliases == ["Ann Lee"]
        assert [(item.kind, item.reason, item.count) for item in result.dropped] == [
            ("property", "ungrounded_alias", 1)
        ]

    def test_source_document_that_no_relation_uses_is_dropped(self) -> None:
        """The document itself is an entity only when a kept relation names it."""
        result = convert_reply(
            ExtractionReply(
                entities=[
                    ReplyEntity(
                        label="Organization", text="Acme", is_source_document=True
                    ),
                    ReplyEntity(label="Person", text="Jo"),
                ]
            ),
            _chunk("Acme names Jo."),
            _SCHEMA,
        )

        assert [entity.text for entity in result.entities] == ["Jo"]
