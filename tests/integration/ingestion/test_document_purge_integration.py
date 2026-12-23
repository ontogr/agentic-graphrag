"""Purge a document's content and evidence against a real Neo4j instance.

A purge hard-deletes every version of one document. Afterwards its text is gone
from every node property, its evidence and search find nothing, and entities
and relations that lost their last evidence are removed. The Document node and its
activation records remain as a tombstone, and other documents are untouched.
"""

import hashlib
import unicodedata
from uuid import uuid4

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import (
    Document,
    DocumentFamily,
    DocumentSection,
    SourceFormat,
    Unit,
    UnitKind,
)
from agrag.common.data_models.evidence import EvidenceSearchMode, FetchStatus
from agrag.common.data_models.extraction import (
    ExtractedClaim,
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.provenance import BoundingBox, PageSpan
from agrag.evidence import (
    entity_search,
    explore_relationships,
    fetch_evidence,
    search_evidence,
)
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import await_indexes, build_test_store
from tests.integration._matching import configure_server_model, join_marked
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


pytestmark = pytest.mark.xdist_group(name="candidate_rows")


class _ProbeGraphExtractor(Extractor):
    """Mention a person and an organization, linked, in chunks with a trigger word.

    With ``describe`` set, a chunk naming the probe gives its mentions a
    description, so the purge must clear that text too.
    """

    def __init__(
        self, name: str, triggers: tuple[str, ...], *, describe: bool = False
    ) -> None:
        """Remember the entity names built from ``name`` and the trigger words."""
        self._name = name
        self._person = f"Zzxqy {name}"
        self._organization = f"Zzxqy Harbor {name}"
        self._triggers = triggers
        self._describe = describe

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Mention the person, the organization and their link when triggered."""
        if not any(trigger in chunk.text for trigger in self._triggers):
            return ExtractionResult(entities=[], relations=[], extractor_name="probe")
        properties: dict[str, object] = {}
        if self._describe and self._name in chunk.text:
            properties = {"description": f"{self._name} dredging ledger"}
        entities = [
            ExtractedEntity(
                chunk_id=chunk.id,  # type: ignore[arg-type]
                label="Person",
                text=self._person,
                char_start=0,
                char_end=len(self._person),
                properties=properties,
            ),
            ExtractedEntity(
                chunk_id=chunk.id,  # type: ignore[arg-type]
                label="Organization",
                text=self._organization,
                char_start=0,
                char_end=len(self._organization),
                properties=properties,
            ),
        ]
        relations = [
            ExtractedRelation(
                chunk_id=chunk.id,  # type: ignore[arg-type]
                label="WORKS_FOR",
                source_index=0,
                target_index=1,
            )
        ]
        return ExtractionResult(
            entities=entities,
            relations=relations,
            extractor_name="probe",
        )


class _QuoteGraphExtractor(Extractor):
    """Link Mara Voss to the harbor office, quoting the sentence of each passage.

    A passage is the probe followed by its text, so by default the quote is that text.
    """

    def __init__(self, probe: str) -> None:
        """Remember the probe and the entity names built from it."""
        self._probe = probe
        self._person = f"Zzxqy Mara Voss {probe}"
        self._organization = f"Zzxqy Harbor Office {probe}"
        self.quote = ""  # words to quote; empty quotes the whole passage
        self.relate = True  # False finds both entities but no relation

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Relate the entities and quote the sentence, when the chunk has the probe."""
        if self._probe not in chunk.text:
            return ExtractionResult(entities=[], relations=[], extractor_name="quote")
        quote = self.quote or chunk.text.removeprefix(self._probe).strip()
        entities = [
            ExtractedEntity(
                chunk_id=chunk.id,  # type: ignore[arg-type]
                label="Person",
                text=self._person,
                char_start=0,
                char_end=len(self._person),
            ),
            ExtractedEntity(
                chunk_id=chunk.id,  # type: ignore[arg-type]
                label="Organization",
                text=self._organization,
                char_start=0,
                char_end=len(self._organization),
            ),
        ]
        relations = (
            [
                ExtractedRelation(
                    chunk_id=chunk.id,  # type: ignore[arg-type]
                    label="WORKS_FOR",
                    source_index=0,
                    target_index=1,
                    quote=quote,
                )
            ]
            if self.relate
            else []
        )
        return ExtractionResult(
            entities=entities, relations=relations, extractor_name="quote"
        )


def _content_hash(text: str) -> str:
    """Hash text the same way the document loaders do."""
    return hashlib.sha256(
        unicodedata.normalize("NFKC", text).encode("utf-8")
    ).hexdigest()


def _prose_document(key: str, text: str) -> Document:
    """Build a prose document with no sections."""
    normalized = unicodedata.normalize("NFKC", text)
    return Document(
        text=normalized,
        title="purge",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=_content_hash(normalized),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(normalized),
        line_count=normalized.count("\n") + 1,
    )


def _structured_document(key: str, probe: str) -> Document:
    """Build a document with a heading, a paragraph and a captioned table.

    The section produces Section, Chunk and Table nodes, so a purge must remove
    every structure label.
    """
    span = PageSpan(page_no=1, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1))
    paragraph = f"The {probe} paragraph records the tide gauge readings."
    caption = f"The {probe} caption lists the pier costs."
    rows = [["item", "cost"], [f"{probe} pier", "12"]]
    text = f"{paragraph}\n\n{caption}"
    section = DocumentSection(
        heading=f"{probe} heading",
        depth=1,
        units=[
            Unit(kind=UnitKind.PARAGRAPH, text=paragraph, pages=[span]),
            Unit(
                kind=UnitKind.TABLE,
                text=caption,
                caption=caption,
                rows=rows,
                header_rows=1,
                pages=[span],
            ),
        ],
    )
    return Document(
        text=text,
        title="structured",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=_content_hash(text),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(text),
        line_count=text.count("\n") + 1,
        sections=[section],
    )


async def _open_graph(
    store: GraphStore,
    name: str,
    triggers: tuple[str, ...],
    *,
    describe: bool = False,
) -> Graph:
    """Open a graph whose extractor links the probe entities in triggered chunks."""
    graph = await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extractor=_ProbeGraphExtractor(name, triggers, describe=describe),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=60),
    )
    await await_indexes(store)
    return graph


async def _open_quote_graph(
    store: GraphStore, extractor: _QuoteGraphExtractor
) -> Graph:
    """Open a graph whose extractor links the probe entities and quotes each passage."""
    graph = await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extractor=extractor,
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=400),
    )
    await await_indexes(store)
    return graph


def _holds_needle(properties: dict[str, object], needle: str) -> bool:
    """Return whether a string property, or a list of strings, holds the needle."""
    for value in properties.values():
        if isinstance(value, str) and needle in value:
            return True
        if isinstance(value, list) and any(
            isinstance(item, str) and needle in item for item in value
        ):
            return True
    return False


async def _text_hits(store: GraphStore, needle: str) -> int:
    """Count nodes and relations with a string property, or a list, holding needle."""
    nodes = await store.execute_read("MATCH (n) RETURN properties(n) AS properties")
    relations = await store.execute_read(
        "MATCH ()-[r]->() RETURN properties(r) AS properties"
    )
    return sum(_holds_needle(row["properties"], needle) for row in [*nodes, *relations])


async def _structure_count(store: GraphStore, key: str) -> int:
    """Count the chunk, section, table and figure nodes of every version."""
    rows = await store.execute_read(
        "MATCH (n) WHERE n.document_node_id = $document_node_id "
        "AND (n:Chunk OR n:Section OR n:Table OR n:Figure) "
        "RETURN count(n) AS nodes",
        {"document_node_id": str(Document.node_id_for(document_key=key))},
    )
    return rows[0]["nodes"]


async def _chunk_ids(store: GraphStore, key: str) -> set[str]:
    """Return the ids of every chunk of one document, in any version."""
    rows = await store.execute_read(
        "MATCH (c:Chunk {document_node_id: $document_node_id}) RETURN c.id AS id",
        {"document_node_id": str(Document.node_id_for(document_key=key))},
    )
    return {str(row["id"]) for row in rows}


async def _works_for_sources(store: GraphStore, name: str) -> list[set[str]]:
    """Return the source chunk ids of each WORKS_FOR relation the probe names."""
    rows = await store.execute_read(
        "MATCH (:Person {name: $person})-[r:WORKS_FOR]->"
        "(:Organization {name: $organization}) "
        "RETURN r.source_chunk_ids AS sources",
        {"person": f"Zzxqy {name}", "organization": f"Zzxqy Harbor {name}"},
    )
    return [set(row["sources"]) for row in rows]


async def _searched_ids(store: GraphStore, key: str, probe: str) -> list[str]:
    """Return the evidence ids that lexical search finds for the probe."""
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        probe,
        mode=EvidenceSearchMode.LEXICAL,
        limit=10,
        scope=frozenset({key}),
    )
    return [hit.evidence_id for hit in found.hits]


async def _quotes_by_document(
    store: GraphStore, probe: str, keys: frozenset[str]
) -> list[tuple[str, str | None]]:
    """Explore the WORKS_FOR relation of the probe person; list each passage's quote."""
    found = await entity_search(
        store,
        BagOfWordsEmbedder(),
        f"Zzxqy Mara Voss {probe}",
        scope=keys,
        labels=["Person"],
        mode=EvidenceSearchMode.LEXICAL,
        limit=5,
    )
    [person] = found.hits
    explored = await explore_relationships(
        store, person.entity_id, scope=keys, relation_types=["WORKS_FOR"]
    )
    return sorted(
        (passage.document_key, passage.quote)
        for edge in explored.edges
        for passage in edge.evidence
    )


async def _purge_activations(store: GraphStore, key: str) -> int:
    """Count the purge activation records of one document."""
    rows = await store.execute_read(
        "MATCH (:Document {document_key: $key})-[:HAS_ACTIVATION]->"
        "(a:DocumentActivation {verb: 'purge'}) RETURN count(a) AS purges",
        {"key": key},
    )
    return rows[0]["purges"]


async def _cleanup(store: GraphStore, keys: list[str], name: str) -> None:
    """Delete the nodes one test wrote under its document keys and probe name."""
    await store.execute_write(
        "MATCH (d:Document) WHERE d.document_key IN $keys "
        "OPTIONAL MATCH (d)-[:HAS_ACTIVATION]->(a) "
        "OPTIONAL MATCH (d)-[:HAS_PART]->(c) "
        "DETACH DELETE a, c, d",
        {"keys": keys},
    )
    await store.execute_write(
        "MATCH (e) WHERE (e:Person OR e:Organization) "
        "AND e.name STARTS WITH 'Zzxqy ' AND e.name CONTAINS $name "
        "DETACH DELETE e",
        {"name": name},
    )
    await store.execute_write(
        "MATCH (a:_MergeAlias) WHERE a.merge_key CONTAINS $name DETACH DELETE a",
        {"name": name.casefold()},
    )


class _ClaimExtractor(_ProbeGraphExtractor):
    """Add one claim about the probe person, held by the organization."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return the probe result with a claim whose text is the passage."""
        result = await super().extract(chunk, schema)
        if not result.entities:
            return result
        claim = ExtractedClaim(
            chunk_id=chunk.id,  # type: ignore[arg-type]
            text=chunk.text,
            about_indexes=[0],
            holder_index=1,
            modality="reported",
            spans=[(0, len(chunk.text))],
        )
        return result.model_copy(update={"claims": [claim]})


async def _claims(store: GraphStore, key: str) -> list[tuple[str, int, int]]:
    """Return text, owner edges and entity edges of each claim of one document."""
    rows = await store.execute_read(
        "MATCH (claim:Claim {document_node_id: $id}) "
        "OPTIONAL MATCH (:Chunk)-[owns:HAS_CLAIM]->(claim) "
        "WITH claim, count(owns) AS owners "
        "OPTIONAL MATCH (claim)-[about:CLAIM_ABOUT]->() "
        "RETURN claim.text AS text, owners, count(about) AS links ORDER BY text",
        {"id": str(Document.node_id_for(document_key=key))},
    )
    return [(row["text"], row["owners"], row["links"]) for row in rows]


class TestDocumentPurge:
    """Purge removes every version's content and evidence and nothing else."""

    async def test_oversized_purge_is_rejected_before_cutover(self) -> None:
        """Oversized stored content is rejected without creating a purge record."""
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe,))
        try:
            await graph.add(documents=[_prose_document(key, f"{probe} record.")])
            document_id = str(Document.node_id_for(document_key=key))
            await store.execute_write(
                "UNWIND range(1, 10001) AS index "
                "CREATE (:_Node:Chunk {id: $prefix + toString(index), "
                "document_node_id: $document_node_id})",
                {
                    "prefix": f"oversized-{uuid4().hex}-",
                    "document_node_id": document_id,
                },
            )

            try:
                await graph.purge_document(key)
            except ValueError as error:
                assert "10000" in str(error)
            else:
                raise AssertionError("oversized purge was not rejected")

            assert await _purge_activations(store, key) == 0
            jobs = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key, verb: 'purge_document'}) "
                "RETURN count(job) AS count",
                {"key": key},
            )
            assert jobs[0]["count"] == 0
        finally:
            await store.execute_write(
                "MATCH (n:Chunk {document_node_id: $document_node_id}) "
                "WHERE n.id STARTS WITH 'oversized-' DETACH DELETE n",
                {"document_node_id": str(Document.node_id_for(document_key=key))},
            )
            await _cleanup(store, [key], probe)
            await store.close()

    async def test_purge_removes_every_version_text_and_evidence(self) -> None:
        """No stored text survives, linked entities go, and evidence is gone."""
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe,))
        try:
            await graph.add(documents=[_structured_document(key, probe)])
            first_ids = await _searched_ids(store, key, probe)
            assert await _works_for_sources(store, probe)
            await graph.add(
                documents=[_prose_document(key, f"{probe} revised tide gauge record.")]
            )
            second_ids = await _searched_ids(store, key, probe)
            assert first_ids and second_ids
            assert await _structure_count(store, key) > 0
            assert await _text_hits(store, probe) > 0
            out_of_scope = await fetch_evidence(
                store, first_ids + second_ids, scope=frozenset()
            )
            assert {outcome.status for outcome in out_of_scope.outcomes} == {
                FetchStatus.UNAVAILABLE
            }

            purged = await graph.purge_document(key)

            assert purged.no_op is False
            assert await _structure_count(store, key) == 0
            assert await _text_hits(store, probe) == 0
            assert await _works_for_sources(store, probe) == []
            outcomes = await fetch_evidence(
                store,
                first_ids + second_ids,
                scope=frozenset({key}),
            )
            assert {o.status for o in outcomes.outcomes} == {FetchStatus.UNAVAILABLE}
            assert await _searched_ids(store, key, probe) == []
            assert await _purge_activations(store, key) == 1
        finally:
            await _cleanup(store, [key], probe)
            await store.close()

    async def test_purge_after_soft_delete_removes_retained_content(self) -> None:
        """A soft-deleted document reads as unavailable, and its purge still runs."""
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe,))
        try:
            await graph.add(documents=[_structured_document(key, probe)])
            evidence_ids = await _searched_ids(store, key, probe)
            assert evidence_ids
            assert await _structure_count(store, key) > 0

            await graph.delete_document(key)
            after_delete = await fetch_evidence(
                store, evidence_ids, scope=frozenset({key})
            )
            assert {outcome.status for outcome in after_delete.outcomes} == {
                FetchStatus.UNAVAILABLE
            }
            assert await _structure_count(store, key) > 0

            purged = await graph.purge_document(key)

            assert purged.no_op is False
            assert await _structure_count(store, key) == 0
            assert await _purge_activations(store, key) == 1
        finally:
            await _cleanup(store, [key], probe)
            await store.close()

    async def test_repeat_purge_is_a_no_op(self) -> None:
        """A second purge of the same key changes nothing and writes no record."""
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe,))
        try:
            await graph.add(documents=[_structured_document(key, probe)])
            await graph.purge_document(key)

            again = await graph.purge_document(key)

            assert again.no_op is True
            assert await _purge_activations(store, key) == 1
            assert await _text_hits(store, probe) == 0
        finally:
            await _cleanup(store, [key], probe)
            await store.close()

    async def test_purge_keeps_other_documents_and_their_shared_evidence(self) -> None:
        """Another document keeps its text, its evidence and its relation sources."""
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        other_probe = f"keepprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        other_key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe, other_probe))
        try:
            await graph.add(
                documents=[
                    _structured_document(key, probe),
                    _prose_document(other_key, f"{other_probe} harbor log entry."),
                ]
            )
            other_ids = await _searched_ids(store, other_key, other_probe)
            other_chunks = await _chunk_ids(store, other_key)
            assert other_ids
            assert any(
                other_chunks <= sources
                for sources in await _works_for_sources(store, probe)
            )

            await graph.purge_document(key)

            outcomes = await fetch_evidence(
                store, other_ids, scope=frozenset({other_key})
            )
            assert {o.status for o in outcomes.outcomes} == {FetchStatus.OK}
            assert await _searched_ids(store, other_key, other_probe) == other_ids
            assert await _text_hits(store, other_probe) > 0
            assert await _works_for_sources(store, probe) == [other_chunks]
        finally:
            await _cleanup(store, [key, other_key], probe)
            await store.close()

    async def test_purge_cleans_relation_citing_document_chunks_without_mentions(
        self,
    ) -> None:
        """A relation that cites purged chunks goes even if no chunk mentions its ends.

        The relation's endpoints lost their mention edges from the document, so the
        purge reaches the relation only through its ``source_chunk_ids``. The
        relation goes, and its endpoints, which no open evidence still supports,
        are pruned with it.
        """
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe,))
        try:
            await graph.add(documents=[_structured_document(key, probe)])
            chunk_ids = await _chunk_ids(store, key)
            assert await _works_for_sources(store, probe)
            await store.execute_write(
                "MATCH (c:Chunk {document_node_id: $document_node_id})"
                "-[m:MENTIONED_IN]->() "
                "DELETE m",
                {"document_node_id": str(Document.node_id_for(document_key=key))},
            )
            assert await _works_for_sources(store, probe)

            purged = await graph.purge_document(key)

            assert purged.no_op is False
            assert await _works_for_sources(store, probe) == []
            stale = await store.execute_read(
                "MATCH ()-[r]->() WHERE any(cid IN r.source_chunk_ids "
                "WHERE cid IN $chunk_ids) RETURN count(r) AS stale",
                {"chunk_ids": sorted(chunk_ids)},
            )
            assert stale[0]["stale"] == 0
            assert await _text_hits(store, probe) == 0
        finally:
            await _cleanup(store, [key], probe)
            await store.close()

    async def test_purge_leaves_no_document_text_in_any_property(self) -> None:
        """A search over every node and relation property finds none of the text.

        The document's chunk text, section heading, table cell and entity
        description all carry the probe or a distinct phrase. After the purge
        none of them is found on any node or relation.
        """
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        phrase = f"{probe} dredging ledger"
        key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe,), describe=True)
        try:
            await graph.add(documents=[_structured_document(key, probe)])
            assert await _text_hits(store, probe) > 0
            assert await _text_hits(store, phrase) > 0

            await graph.purge_document(key)

            assert await _text_hits(store, probe) == 0
            assert await _text_hits(store, phrase) == 0
            assert await _text_hits(store, f"{probe} heading") == 0
            assert await _text_hits(store, f"{probe} pier") == 0
        finally:
            await _cleanup(store, [key], probe)
            await store.close()

    async def test_purge_clears_description_of_entity_another_document_shares(
        self,
    ) -> None:
        """An entity another document still cites loses the purged description.

        Both documents mention the same person and organization. Only the purged
        document describes them, so the shared entities must keep their evidence
        and drop the description it contributed.
        """
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        other_probe = f"keepprobe{uuid4().hex[:8]}"
        phrase = f"{probe} dredging ledger"
        key = f"purge://{uuid4().hex}"
        other_key = f"purge://{uuid4().hex}"
        graph = await _open_graph(store, probe, (probe, other_probe), describe=True)
        try:
            await graph.add(documents=[_structured_document(key, probe)])
            await graph.add(
                documents=[_prose_document(other_key, f"{other_probe} harbor log.")]
            )
            assert await _text_hits(store, phrase) > 0
            assert await _works_for_sources(store, probe)

            await graph.purge_document(key)

            assert await _works_for_sources(store, probe)
            assert await _text_hits(store, phrase) == 0
            assert await _text_hits(store, probe) > 0
        finally:
            await _cleanup(store, [key, other_key], probe)
            await store.close()

    async def test_quote_follows_its_passage_through_update_delete_and_purge(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each passage's quote is shown, replaced, hidden and then purged with it.

        Two documents state the same relation in different words. Updating one
        replaces its quote and leaves the other alone. Soft deleting it hides its
        quote. Adding the same text again shows the newer quote only, and a
        re-extraction that finds no relation hides the quote. Purging it removes
        every quote text from the store.
        """
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        other_key = f"purge://{uuid4().hex}"
        keys = frozenset({key, other_key})
        first_quote = f"Mara Voss keeps the books for the harbor office {uuid4().hex}."
        other_quote = f"The harbor office employs Mara Voss as clerk {uuid4().hex}."
        token_a, token_b = uuid4().hex, uuid4().hex
        sentence_a = f"Mara Voss audits the accounts {token_a}."
        sentence_b = f"The harbor office trusts the audit {token_b}."
        revised = f"{probe} {sentence_a} {sentence_b}"
        extractor = _QuoteGraphExtractor(probe)
        configure_server_model(monkeypatch, join_marked(probe))
        graph = await _open_quote_graph(store, extractor)
        try:
            await graph.add(
                documents=[
                    _prose_document(key, f"{probe} {first_quote}"),
                    _prose_document(other_key, f"{probe} {other_quote}"),
                ]
            )
            assert await _quotes_by_document(store, probe, keys) == sorted(
                [(key, first_quote), (other_key, other_quote)]
            )

            extractor.quote = sentence_a
            await graph.add(documents=[_prose_document(key, revised)])
            assert await _quotes_by_document(store, probe, keys) == sorted(
                [(key, sentence_a), (other_key, other_quote)]
            )

            await graph.delete_document(key)
            assert await _quotes_by_document(store, probe, keys) == [
                (other_key, other_quote)
            ]

            extractor.quote = sentence_b
            await graph.add(documents=[_prose_document(key, revised)])
            assert await _quotes_by_document(store, probe, keys) == sorted(
                [(key, sentence_b), (other_key, other_quote)]
            )

            extractor.relate = False
            await graph.update(key, document=_prose_document(key, revised), force=True)
            assert await _quotes_by_document(store, probe, keys) == [
                (other_key, other_quote)
            ]

            await graph.delete_document(key)
            await graph.purge_document(key)

            assert await _quotes_by_document(store, probe, keys) == [
                (other_key, other_quote)
            ]
            for quote in (first_quote, token_a, token_b):
                assert await _text_hits(store, quote) == 0
            assert await _text_hits(store, other_quote) > 0
        finally:
            await _cleanup(store, [key, other_key], probe)
            await store.close()

    async def test_claims_follow_their_passage_and_stay_out_of_entity_reads(
        self,
    ) -> None:
        """A retried add keeps one claim, a new version adds its own, a purge ends all."""
        store = build_test_store()
        await store.connect()
        probe = f"purgeprobe{uuid4().hex[:8]}"
        key = f"purge://{uuid4().hex}"
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            extractor=_ClaimExtractor(probe, (probe,)),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=400),
        )
        await await_indexes(store)
        first = _prose_document(key, f"{probe} first record.")
        try:
            added = await graph.add(documents=[first])
            await graph.add(documents=[first])
            assert added.storage.claims_written == 1
            assert await _claims(store, key) == [(f"{probe} first record.", 1, 2)]

            found = await entity_search(
                store,
                BagOfWordsEmbedder(),
                f"Zzxqy {probe}",
                scope=frozenset({key}),
                mode=EvidenceSearchMode.LEXICAL,
                limit=10,
            )
            assert {hit.label for hit in found.hits} == {"Person", "Organization"}
            for hit in found.hits:
                explored = await explore_relationships(
                    store, hit.entity_id, scope=frozenset({key})
                )
                assert {edge.relation_type for edge in explored.edges} == {"WORKS_FOR"}

            await graph.add(documents=[_prose_document(key, f"{probe} second record.")])
            # The closed version keeps its claim with its chunk, without the links
            # to the entities that the update pruned.
            assert await _claims(store, key) == [
                (f"{probe} first record.", 1, 0),
                (f"{probe} second record.", 1, 2),
            ]

            await graph.purge_document(key)
            assert await _claims(store, key) == []
        finally:
            await store.execute_write(
                "MATCH (c:Claim) WHERE c.text CONTAINS $probe DETACH DELETE c",
                {"probe": probe},
            )
            await _cleanup(store, [key], probe)
            await store.close()
