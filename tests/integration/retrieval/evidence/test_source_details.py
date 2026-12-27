"""Verify source line and publication data through ingestion, search and fetch."""

from datetime import date
from pathlib import Path

from agrag.chunking import Chunker
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import Document
from agrag.common.data_models.evidence import EvidenceSearchMode, VersionStatus
from agrag.common.data_models.navigation import NavigationRelation
from agrag.evidence import fetch_evidence, search_evidence
from agrag.evidence.navigate import navigate_document_tree
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.e2e._artifact import write_artifact
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
)


async def test_search_and_fetch_report_source_details(tmp_path: Path) -> None:
    """Find heading-only keywords and cite the original file lines."""
    markdown = tmp_path / "release.md"
    mdx = tmp_path / "setup.mdx"
    plain = tmp_path / "service.txt"
    outer_heading = "Releasecodename " + "long " * 45
    markdown.write_text(
        "---\ntitle: Release\ndate: 2026-11-29\nstatus: published\n---\n"
        f"# {outer_heading.rstrip()}\n\n## Changes\n\n"
        "The release adds filters.\n"
    )
    mdx.write_text(
        "---\ntitle: Setup\ndate: 2026-12-01\n---\n"
        "import Diagram from './Diagram'\n\n"
        '# Setup\n\n<Diagram\n  name="setup" />\n\n'
        "Install the connector.\n"
    )
    plain.write_text("The service\nis ready.\n")
    sources = {
        Document.node_id_for(document_key=str(path)): path
        for path in (markdown, mdx, plain)
    }

    async with isolated_test_store() as (store, _):
        await store.connect()
        embedder = BagOfWordsEmbedder()
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embedder,
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=32),
        )
        added = await graph.add(sources=tmp_path, return_chunks=True)
        assert {chunk.document_node_id for chunk in added.chunks} == set(sources)
        for chunk in added.chunks:
            start, end = chunk.provenance.line_start, chunk.provenance.line_end
            assert start is not None and end is not None
            lines = sources[chunk.document_node_id].read_text().splitlines()
            excerpt = " ".join(lines[start - 1 : end])
            words = chunk.body_text.split()
            assert words[0] in excerpt and words[-1] in excerpt

        scope = frozenset({"*"})
        expected = [
            ("Releasecodename", markdown, date(2026, 11, 29), (10, 10)),
            ("connector", mdx, date(2026, 12, 1), (12, 12)),
            ("service", plain, None, (1, 2)),
        ]
        results = []
        for term, path, published_at, lines in expected:
            search = await search_evidence(
                store, embedder, term, mode=EvidenceSearchMode.LEXICAL, scope=scope
            )
            hit = next(hit for hit in search.hits if hit.document_key == str(path))
            if path == markdown:
                assert term not in hit.text
                assert hit.heading_path[0].startswith(term)
            assert hit.published_at == published_at
            assert (hit.location.line_start, hit.location.line_end) == lines
            fetch = await fetch_evidence(store, [hit.evidence_id], scope=scope)
            outcome = fetch.outcomes[0]
            assert outcome.version_status is VersionStatus.LATEST_INGEST
            assert outcome.published_at == published_at
            assert outcome.location is not None
            assert (outcome.location.line_start, outcome.location.line_end) == lines
            results.append(outcome)

        assert results[0].document_metadata == {
            "title": "Release",
            "date": "2026-11-29",
            "status": "published",
        }
        assert results[2].document_metadata == {}

        markdown.write_text(
            markdown.read_text()
            .replace("adds filters", "adds sorting")
            .replace("date: 2026-11-29", "date: 2026-12-05")
        )
        await graph.add(sources=markdown)
        earlier = await fetch_evidence(store, [results[0].evidence_id], scope=scope)
        assert earlier.outcomes[0].version_status is VersionStatus.EARLIER_INGEST
        assert earlier.outcomes[0].published_at is None
        assert earlier.outcomes[0].document_metadata == {}

        write_artifact(
            "evidence_source_details",
            {
                "fetched": [outcome.model_dump(mode="json") for outcome in results],
                "earlier": earlier.model_dump(mode="json"),
            },
        )


async def test_rechunking_marks_the_closed_passage_as_an_earlier_ingest(
    tmp_path: Path,
) -> None:
    """Fetch and navigation identify closed chunks even when body text is unchanged."""
    source = tmp_path / "guide.md"
    source.write_text("# Setup\n\nInstall the connector.\n")
    scope = frozenset({"*"})

    async with isolated_test_store() as (store, _):
        await store.connect()
        embedder = BagOfWordsEmbedder()
        extraction = ExtractionSettings(mode="gliner")
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embedder,
            extractor=NoEntityExtractor(),
            extraction_settings=extraction,
            chunker=Chunker(size=32),
        )
        await graph.add(sources=source)
        found = await search_evidence(
            store, embedder, "connector", mode=EvidenceSearchMode.LEXICAL, scope=scope
        )
        [hit] = found.hits
        rechunked = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embedder,
            extractor=NoEntityExtractor(),
            extraction_settings=extraction,
            chunker=Chunker(size=64),
        )
        await rechunked.add(sources=source)
        [outcome] = (
            await fetch_evidence(store, [hit.evidence_id], scope=scope)
        ).outcomes
        assert outcome.text == hit.text
        assert outcome.version_status is VersionStatus.EARLIER_INGEST
        navigation = await navigate_document_tree(
            store, hit.evidence_id, NavigationRelation.PREVIOUS, scope=scope
        )
        assert navigation.version_status is VersionStatus.EARLIER_INGEST
