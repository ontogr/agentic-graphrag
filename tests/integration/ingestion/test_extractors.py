"""Integration tests for the Extractor implementations.

BAMLExtractor tests hit a real OpenAI-compatible endpoint. GlinerExtractor
tests download and run a real GLiNER2.5 model. Both skip gracefully when
their prerequisites are not available.
"""

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.provenance import TextProvenance
from agrag.ingestion.extract import (
    GlinerExtractor,
)
from agrag.ingestion.settings import ExtractionSettings


_PARAGRAPH = (
    "Ada Lovelace worked at the Analytical Engine Company in London. "
    "She collaborated with Charles Babbage on the design of the engine."
)
_DOC_ID = uuid4()


def _chunk(text: str = _PARAGRAPH) -> Chunk:
    """Build a minimal Chunk for extraction tests."""
    return Chunk(
        id=uuid4(),
        document_node_id=_DOC_ID,
        text=text,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        provenance=TextProvenance(char_start=0, char_end=len(text)),
    )


def _has_gliner2() -> bool:
    """Return True when the gliner2 package is importable."""
    try:
        import gliner2  # noqa: F401, PLC0415

        return True
    except ImportError:
        return False


# ── BAMLExtractor ──────────────────────────────────────────────────────


# ── GlinerExtractor ────────────────────────────────────────────────────


class TestGlinerExtractorIntegration:
    """GlinerExtractor extracts entities and relations with a real model."""

    @pytest.mark.skipif(not _has_gliner2(), reason="gliner2 not installed")
    async def test_extracts_entities_from_paragraph(self) -> None:
        """A real GLiNER2.5 model returns recognized entities."""
        extractor = GlinerExtractor()
        result = await extractor.extract(_chunk(), DEFAULT_SCHEMA)

        assert isinstance(result, ExtractionResult)
        assert result.extractor_name == "gliner"
        assert len(result.entities) > 0
        for entity in result.entities:
            assert entity.label in {e.label for e in DEFAULT_SCHEMA.entities}
            assert entity.text
            if entity.char_start is None or entity.char_end is None:
                pytest.fail("GLiNER must return a text span for every entity")
            assert entity.char_start < entity.char_end
            assert entity.confidence is not None
            assert entity.confidence >= 0.5

    @pytest.mark.skipif(not _has_gliner2(), reason="gliner2 not installed")
    async def test_relation_indices_reference_valid_entities(self) -> None:
        """Every relation's source and target index points to a real entity."""
        extractor = GlinerExtractor()
        result = await extractor.extract(_chunk(), DEFAULT_SCHEMA)

        for rel in result.relations:
            assert 0 <= rel.source_index < len(result.entities)
            assert 0 <= rel.target_index < len(result.entities)

    @pytest.mark.skipif(not _has_gliner2(), reason="gliner2 not installed")
    async def test_extracted_labels_match_schema(self) -> None:
        """No entity or relation label is outside the schema."""
        extractor = GlinerExtractor()
        result = await extractor.extract(_chunk(), DEFAULT_SCHEMA)

        schema_entity_labels = {e.label for e in DEFAULT_SCHEMA.entities}
        schema_relation_labels = {r.label for r in DEFAULT_SCHEMA.relations}
        for entity in result.entities:
            assert entity.label in schema_entity_labels
        for rel in result.relations:
            assert rel.label in schema_relation_labels

    @pytest.mark.skipif(not _has_gliner2(), reason="gliner2 not installed")
    async def test_entities_and_relations_carry_confidence(
        self, tmp_path: Path
    ) -> None:
        """A real model supplies a bounded score for each extracted item."""
        result = await GlinerExtractor().extract(_chunk(), DEFAULT_SCHEMA)

        assert result.entities
        assert result.relations
        for entity in result.entities:
            assert entity.confidence is not None
            assert 0.5 <= entity.confidence <= 1.0
        for relation in result.relations:
            assert relation.confidence is not None
            assert 0.5 <= relation.confidence <= 1.0
        (tmp_path / "extraction.json").write_text(result.model_dump_json(indent=2))

    @pytest.mark.skipif(not _has_gliner2(), reason="gliner2 not installed")
    async def test_bf16_model_still_extracts(self) -> None:
        """Casting the loaded model to bf16 leaves it able to extract."""
        result = await GlinerExtractor(
            settings=ExtractionSettings(dtype="bf16")
        ).extract(_chunk(), DEFAULT_SCHEMA)

        assert result.entities


# ── Escalation ─────────────────────────────────────────────────────────
