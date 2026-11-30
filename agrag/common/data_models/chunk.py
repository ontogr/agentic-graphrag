"""The Chunk model: one retrieval-sized piece of a Document."""

import json
import re
from collections.abc import Mapping
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from agrag.common.data_models.client_work import ChunkLlmWork
from agrag.common.data_models.data_point import DataPoint
from agrag.common.data_models.graph_record import NodeRecord
from agrag.common.data_models.provenance import PageProvenance, TextProvenance


# The fixed system label every Chunk node is written with.
CHUNK_LABEL = "Chunk"

# The properties the chunk full-text index covers. Heading words reach search
# through ``heading_text`` even when a heading stays out of the chunk body.
CHUNK_FULLTEXT_PROPERTIES: tuple[str, ...] = ("text", "heading_text")


def _clean_heading(heading: str) -> str:
    """Make a heading safe to place in a prompt line."""
    return re.sub(r"-{3,}", "-", " ".join(heading.split()))


def _llm_work_properties(work: ChunkLlmWork) -> dict[str, object]:
    """Return the flat node properties of one chunk's language work."""
    properties: dict[str, object] = {"llm_state": work.state}
    optional = {
        "llm_rank_group": work.rank_group,
        "llm_rank_score": work.rank_score,
        "local_result": work.local_result,
        "client_result": work.client_result,
        "client_model": work.client_model,
        "client_prompt": work.client_prompt,
    }
    for name, value in optional.items():
        if value is not None:
            properties[name] = value
    return properties


class Chunk(DataPoint):
    """One retrieval-sized piece of a Document.

    Attributes:
        document_id: The id of the persisted Document graph node this chunk
            belongs to (see ``Document.node_id_for``). It stays stable across
            content versions of the same logical document. Per-version
            identity lives in ``Chunk.id`` instead.
        content_hash: The content hash of the document version this chunk was
            cut from, as a 64-character lowercase hexadecimal SHA-256 digest. It
            stays on the chunk after the document changes, so a superseded chunk
            still names the text it came from.
        index: The position of the chunk within its document, from 0.
        text: The chunk text, including any headings placed inline.
        body_text: The text aligned to the provenance offsets. It includes any
            heading that falls inside that range and omits headings placed before
            it. Defaults to ``text`` when no heading was placed inline.
        provenance: The location of this chunk in its source. A text source gives
            character offsets. A source with page layout gives pages and boxes, and
            a source with neither gives no page spans.
        heading_path: The headings that contain this chunk, from outermost to
            innermost. Empty for a chunk with no heading above it.
        content_kind: ``"text"`` for a chunk of running text and ``"table"`` for a
            chunk made from a table.
        chunker: The name of the chunker that made this chunk. ``None`` for a chunk
            written before chunkers were recorded.
        chunker_hash: The fingerprint of the settings of the chunker that made this
            chunk. ``None`` for a chunk written before chunkers were recorded.
        schema_fingerprint: The structure hash of the schema of the run that made
            this chunk. ``None`` for a chunk written before runs were recorded.
        extraction_fingerprint: The hash of the descriptions, extraction settings
            and model name of that run. ``None`` for the same chunks.
        section_ids: The node ids of the sections whose text the chunk holds, in
            reading order. Empty for a document with no sections.
        llm_work: The language work recorded on the chunk in client mode.
            ``None`` for a chunk written in another mode or one with no work.
    """

    id: UUID | None = None
    document_id: UUID
    content_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    index: int = 0
    text: str
    body_text: str = ""
    provenance: TextProvenance | PageProvenance = Field(discriminator="kind")
    heading_path: list[str] = Field(default_factory=list)
    content_kind: Literal["text", "table"] = "text"
    chunker: str | None = None
    chunker_hash: str | None = None
    schema_fingerprint: str | None = None
    extraction_fingerprint: str | None = None
    embedding: list[float] | None = None
    section_ids: list[UUID] = Field(default_factory=list)
    llm_work: ChunkLlmWork | None = None

    @model_validator(mode="before")
    @classmethod
    def _default_body_text(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("body_text"):
            return {**data, "body_text": data.get("text", "")}
        return data

    @model_validator(mode="before")
    @classmethod
    def _restore_llm_work(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "llm_state" not in data:
            return data
        return {
            **data,
            "llm_work": {
                "state": data.get("llm_state"),
                "rank_group": data.get("llm_rank_group"),
                "rank_score": data.get("llm_rank_score"),
                "local_result": data.get("local_result"),
                "client_result": data.get("client_result"),
                "client_model": data.get("client_model"),
                "client_prompt": data.get("client_prompt"),
            },
        }

    @model_validator(mode="after")
    def _check_section_refs(self) -> "Chunk":
        for heading in self.heading_path:
            if not heading.strip():
                raise ValueError("heading_path must not hold a blank heading")
        if len(set(self.section_ids)) != len(self.section_ids):
            raise ValueError("section_ids must not repeat a section")
        return self

    @model_validator(mode="after")
    def _check_provenance(self) -> "Chunk":
        if isinstance(self.provenance, TextProvenance):
            start, end = self.provenance.char_start, self.provenance.char_end
            if not 0 <= start <= end:
                raise ValueError("text provenance needs 0 <= char_start <= char_end")
        if self.content_kind == "table" and isinstance(self.provenance, TextProvenance):
            raise ValueError("a table chunk must carry page provenance")
        return self

    @model_validator(mode="after")
    def _resolve_id(self) -> "Chunk":
        if self.id is None:
            raise ValueError("Chunk.id must be set by the chunker.")
        return self

    @classmethod
    def from_node(cls, properties: Mapping[str, Any]) -> "Chunk":
        """Build a Chunk from the flat properties of a stored Chunk node.

        Args:
            properties: The stored node properties, including ``id`` as the node
                id string. ``to_node_record().properties`` omits ``id``, which
                lives on the record, so merge it in first. ``provenance`` may be
                the JSON text that ``to_node_record`` writes or the decoded
                mapping.

        Returns:
            The validated Chunk.

        Raises:
            ValueError: A property is missing, is not JSON when it should be, or
                does not validate. Pydantic's ValidationError is a ValueError.
        """
        data = dict(properties)
        provenance = data.get("provenance")
        if isinstance(provenance, str):
            data["provenance"] = json.loads(provenance)
        return cls.model_validate(data)

    @property
    def contextual_text(self) -> str:
        """The text with its heading path above it, for embedding and reranking.

        A chunk whose body already carries the headings returns its text unchanged.
        Heading context is added only when headings live in metadata, as with a
        table or a heading too long to fit in the body. When only outer headings
        are missing, they go above the text. When a heading is missing below an
        inline one, the whole path goes above the text to keep its order. Offsets
        do not change.
        """
        headings = self.heading_path
        if headings and self.body_text != self.text:
            padded_text = f"\n\n{self.text}\n\n"
            missing = [
                heading
                for heading in headings
                if f"\n\n{heading}\n\n" not in padded_text
            ]
            if missing == headings[: len(missing)]:
                headings = missing
        if not headings:
            return self.text
        label = " > ".join(_clean_heading(heading) for heading in headings)
        return f"{label}\n\n{self.text}"

    def section_label(self) -> str | None:
        """Return the heading path as one line, or ``None`` when the path is empty.

        Whitespace runs in a heading become one space, and runs of three or more
        dashes become one dash, so a heading cannot end the text block of the
        extraction prompt.
        """
        if not self.heading_path:
            return None
        return " > ".join(_clean_heading(heading) for heading in self.heading_path)

    def to_node_record(self) -> NodeRecord:
        """Return this chunk as a GraphStore write record.

        Provenance is flattened to a plain JSON-safe dict via model_dump.
        GraphStore's own serialize.node_params only converts UUIDs and walks
        containers.

        Raises:
            ValueError: id is None.
        """
        if self.id is None:
            raise ValueError("Chunk.id must be set before writing to GraphStore.")
        properties: dict[str, object] = {
            "document_id": str(self.document_id),
            "content_hash": self.content_hash,
            "index": self.index,
            "text": self.text,
            "provenance": json.dumps(self.provenance.model_dump(mode="json")),
            "heading_path": self.heading_path,
            "content_kind": self.content_kind,
            "created_at": self.created_at.isoformat(),
        }
        if self.body_text != self.text:
            properties["body_text"] = self.body_text
        if isinstance(self.provenance, TextProvenance) and len(self.body_text) == (
            self.provenance.char_end - self.provenance.char_start
        ):
            properties["char_start"] = self.provenance.char_start
            properties["char_end"] = self.provenance.char_end
        if self.chunker is not None:
            properties["chunker"] = self.chunker
        if self.chunker_hash is not None:
            properties["chunker_hash"] = self.chunker_hash
        if self.schema_fingerprint is not None:
            properties["schema_fingerprint"] = self.schema_fingerprint
        if self.extraction_fingerprint is not None:
            properties["extraction_fingerprint"] = self.extraction_fingerprint
        if self.section_ids:
            properties["section_ids"] = [str(i) for i in self.section_ids]
        label = self.section_label()
        if label is not None:
            properties["heading_text"] = label
        if self.embedding is not None:
            properties["embedding"] = self.embedding
        if self.llm_work is not None:
            properties.update(_llm_work_properties(self.llm_work))
        return NodeRecord(id=self.id, labels=[CHUNK_LABEL], properties=properties)
