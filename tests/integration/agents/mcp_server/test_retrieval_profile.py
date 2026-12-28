"""Integration tests for the tool profiles over an in-memory MCP client.

A client of the retrieval-memory profile works with the ids in the replies of the
five read tools, as an agent does. The mill has a document that the scope leaves out.
"""

import re
from collections.abc import AsyncGenerator, Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client

import agrag.evidence
from agrag.chunking import Chunker
from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.embedding.base import EmbeddingUnavailableError
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import (
    graph_server,
    run_job,
    text_of,
)
from tests.integration.retrieval.evidence import _scripted as mill
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    make_document,
)


_QUESTION = "Who said that the mill wheel is cracked?"
_TOOLS = {
    "agrag_get_started",
    "agrag_search",
    "agrag_open",
    "agrag_list_neighbors",
    "agrag_find_path",
}
_SKILL = (
    Path(agrag.evidence.__file__).parent
    / "retrieval_skills"
    / "agrag-retrieval"
    / "SKILL.md"
)
# Names and words that appear only in documents outside the scope.
_HIDDEN = ("Ira Moss", "bought")
_DIARY = "mill://diary"
_GUIDE_FILE = "retrieval_skills/agrag-retrieval/SKILL.md"
_DIARY_DAYS = [
    f"Tag {number}: Die Brücke über den Fluß war gesperrt — «größte Vorsicht», "
    f"schrieb Zoë “{number}” ins Buch. 灯台の光は消えなかった。"
    for number in range(60)
]
_DIARY_TEXT = "\n\n".join([*_DIARY_DAYS, "Das Buch gehört Jörg."])


_PARTLY = "mill://partly"
_PARTLY_MARKER = "Explode"
_PARTLY_TEXT = "\n\n".join(
    [
        f"Harbour lamp {number} was lit at dusk and trimmed by the keeper."
        for number in range(120)
    ]
    + [f"{_PARTLY_MARKER}. The harbour lamp was repaired afterwards."]
)


class _StopsAtMarker(BagOfWordsEmbedder):
    """Fail the embedding of any text that holds the marker."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Raise when a text holds the marker, so the add stops partway."""
        if any(_PARTLY_MARKER in text for text in texts):
            raise RuntimeError("embedder unavailable")
        return await super().embed(texts)


class _ReadyAfterOneEmbed(BagOfWordsEmbedder):
    """Report the model as still preparing for the first query, then as ready."""

    def __init__(self) -> None:
        """Start with the first embedding still to be answered."""
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Raise the preparing error on the first call only."""
        self.calls += 1
        if self.calls == 1:
            raise EmbeddingUnavailableError(
                "the embedding model is still preparing; retry when it is ready"
            )
        return await super().embed(texts)


class _NoPassageIndex:
    """A store whose passage indexes cannot be searched."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def __getattr__(self, name: str) -> Any:
        """Return everything else from the real store."""
        return getattr(self._store, name)

    async def fulltext_search_call(self, *, label: str, **kwargs: Any) -> Any:
        """Fail for passages only."""
        if label == CHUNK_LABEL:
            raise RuntimeError("connection lost")
        return await self._store.fulltext_search_call(label=label, **kwargs)

    async def vector_search_call(self, *, label: str, **kwargs: Any) -> Any:
        """Fail for passages only."""
        if label == CHUNK_LABEL:
            raise RuntimeError("connection lost")
        return await self._store.vector_search_call(label=label, **kwargs)


@pytest.fixture
async def store() -> AsyncGenerator[GraphStore, None]:
    """Give an empty store."""
    async with isolated_test_store() as (real, _):
        yield real


@pytest.fixture
async def graph(store: GraphStore) -> Graph:
    """Write the mill documents."""
    return await mill.open_mill(store)


def _client(store: Any, *more: str, **settings: Any) -> Client:
    """Return a client of a retrieval-memory server over the open documents."""
    keys = ",".join(sorted({*mill.OPEN_SCOPE, *more}))
    return Client(
        graph_server(
            store,
            **{"profile": "retrieval-memory", "scope_document_keys": keys, **settings},
        )
    )


async def _call(client: Client, tool: str, **arguments: Any) -> str:
    """Return the text of a call that succeeds."""
    result = await client.call_tool(tool, arguments)
    assert result.is_error is False, text_of(result)
    assert result.structured_content is None
    return text_of(result)


async def _refusal(client: Client, tool: str, **arguments: Any) -> str:
    """Return the message of a call that is refused."""
    result = await client.call_tool(tool, arguments)
    assert result.is_error is True, text_of(result)
    return text_of(result)


def _ids(text: str, kinds: str = "ERCSPD") -> list[str]:
    """Return every id in a text once, in order."""
    return list(dict.fromkeys(re.findall(rf"\b[{kinds}]\d+[a-z]{{4}}\b", text)))


def _cursors(text: str) -> list[str]:
    """Return the cursors that a reply names, each once."""
    return list(dict.fromkeys(re.findall(r'\{"cursor": "([^"]+)"\}', text)))


async def _all_pages(client: Client, tool: str, **arguments: Any) -> list[str]:
    """Return every reply of one answer."""
    pages = [await _call(client, tool, **arguments)]
    while cursors := _cursors(pages[-1].split("\n\n", 1)[0]):
        pages.append(await _call(client, tool, cursor=cursors[0]))
    return pages


def _joined(pages: list[str], *, whole_starts: bool) -> str:
    """Return the text of an answer without the lines that a reply adds.

    Args:
        pages: The replies.
        whole_starts: Whether an answer in one reply has no line of its own.
    """
    text = ""
    for page in pages:
        body = page.split("\n\n", 1)[1].split("\n\nTHIS IS NOT THE END. ", 1)[0]
        if len(pages) == 1 and whole_starts:
            return body
        first, body = body.split("\n", 1)
        piece = re.search(r"Characters \d+ to (\d+) of (\d+)\.$", first)
        text += body
        if piece is None or piece[1] == piece[2]:
            text += "\n"
    return text.removesuffix("\n")


async def _decide_and_revise(client: Client) -> dict[str, Any]:
    """Look up a claim, decide from its source, and replace the decision."""
    found = await _call(client, "agrag_search", query=_QUESTION, target="claims")
    claim = await _call(client, "agrag_open", ids=_ids(found, "C")[:1])
    source = await _call(client, "agrag_open", ids=_ids(claim, "S")[:1])
    [evidence_id] = re.findall(r"Lasting id: (\S+)", source)
    await _call_structured(
        client,
        "agrag_create_task",
        task_name="wheel",
        goal="Decide on the wheel",
        request_id="create",
    )
    decision = {
        "rationale": "The source says so.",
        "supports": [{"evidence_id": evidence_id}],
        "assumptions": [],
        "open_questions": [],
    }
    recorded = await _call_structured(
        client,
        "agrag_record_decision",
        task_name="wheel",
        choice_key="wheel",
        conclusion="Replace the wheel.",
        request_id="record",
        **decision,
    )
    await _call_structured(
        client,
        "agrag_supersede_decision",
        decision_id=recorded["decision"]["id"],
        conclusion="Repair the wheel.",
        reason="A repair is cheaper.",
        request_id="supersede",
        **decision,
    )
    return await _call_structured(client, "agrag_list_decisions", task_name="wheel")


async def _call_structured(
    client: Client, tool: str, **arguments: Any
) -> dict[str, Any]:
    """Return the structured result of a call that succeeds."""
    result = await client.call_tool(tool, arguments)
    assert result.is_error is False, text_of(result)
    return result.structured_content


class TestProfiles:
    """Each profile serves its own tools, and the full profile serves them all."""

    async def test_the_narrow_profiles_split_the_full_menu(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """A tool outside a profile is neither listed nor callable."""
        menus = {}
        for profile in ("full", "ingestion", "retrieval-memory"):
            async with Client(graph_server(store, profile=profile)) as client:
                tools = (await client.list_tools()).tools
                menus[profile] = {tool.name: tool for tool in tools}
                if profile == "retrieval-memory":
                    instructions = client.instructions or ""
                    write = await client.call_tool(
                        "agrag_add_document",
                        {"document_key": _DIARY, "text": "Nobody came."},
                    )
                    documents = await _call_structured(client, "agrag_list_documents")
                if profile == "ingestion":
                    read = await client.call_tool("agrag_search", {"query": "Ada"})
        full = menus["full"]
        ingestion, memory = menus["ingestion"], menus["retrieval-memory"]

        assert (len(ingestion), len(memory), len(full)) == (23, 28, 49)
        assert ingestion.keys() | memory.keys() == full.keys()
        assert ingestion.keys() & memory.keys() == {
            "agrag_guide",
            "agrag_list_documents",
        }
        assert memory.keys() >= _TOOLS
        assert [memory[name] for name in _TOOLS] == [full[name] for name in _TOOLS]
        assert write.is_error and read.is_error
        assert _DIARY not in str(documents)
        assert len(instructions.split("\n")[0]) <= 250
        assert "agrag_get_started" in instructions

    async def test_memory_decides_from_a_document_and_revises(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """A read-only connection can still look up but cannot decide."""
        async with _client(store) as client:
            current = await _decide_and_revise(client)
        async with _client(store, read_only=True) as client:
            await _call(client, "agrag_search", query=_QUESTION)
            refused = await _refusal(
                client,
                "agrag_create_task",
                task_name="other",
                goal="Decide",
                request_id="other",
            )

        assert "Repair the wheel." in str(current)
        assert "read-only" in refused

    async def test_ingestion_imports_and_full_does_the_whole_workflow(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """An import finishes as a job, and one full connection also decides."""
        added = {"document_key": _DIARY, "text": "Nobody came."}
        async with Client(graph_server(store, profile="ingestion")) as client:
            imported = await run_job(client, "agrag_add_document", added)
        keys = ",".join(sorted({*mill.OPEN_SCOPE, _DIARY}))
        async with Client(graph_server(store, scope_document_keys=keys)) as client:
            updated = await run_job(
                client, "agrag_update_document", {**added, "text": "Zoë came."}
            )
            passages = await _call(
                client, "agrag_search", query="Zoë came", target="passages"
            )
            current = await _decide_and_revise(client)

        assert imported["state"] == updated["state"] == "done"
        assert "Zoë came." in passages
        assert "Repair the wheel." in str(current)


class TestRetrievalTools:
    """Five tools answer from the graph, and say what they could not do."""

    async def test_parallel_first_calls_share_their_ids(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """A search in the same batch as the guide works, and both use one view."""
        replies: dict[str, str] = {}

        async with _client(store) as client:

            async def call(tool: str, name: str, **arguments: Any) -> None:
                replies[name] = await _call(client, tool, **arguments)

            async with anyio.create_task_group() as group:
                group.start_soon(lambda: call("agrag_get_started", "guide"))
                for target in ("graph", "entities", "claims"):
                    group.start_soon(
                        lambda target=target: call(
                            "agrag_search", target, query=_QUESTION, target=target
                        )
                    )
            opened = await _call(
                client,
                "agrag_open",
                ids=_ids(replies["claims"], "C") + _ids(replies["entities"], "E"),
            )

        frontmatter, guide = _SKILL.read_text(encoding="utf-8").split("\n---\n\n", 1)
        assert replies["guide"].count(guide) == 1
        assert frontmatter not in replies["guide"]
        assert set(re.findall(r"agrag_\w+", replies["guide"])) == _TOOLS
        assert "TRUSTS" in replies["guide"]
        assert set(_ids(replies["entities"], "E")) == set(_ids(replies["graph"], "E"))
        assert "Not opened" not in opened

    async def test_every_id_opens_lists_and_connects_and_nothing_hidden_shows(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """Bad ids among good ones cost only their own item, and paths connect."""
        await graph.add(
            documents=[make_document(mill.PUPILS, mill.LATER[mill.PUPILS].text)]
        )
        async with _client(store, mill.LEDGER) as wide:
            hidden = await _call(
                wide, "agrag_search", query="Ira Moss", target="passages"
            )
            hidden_open = await _call(wide, "agrag_open", ids=_ids(hidden, "P")[:1])
        [hidden_lasting] = re.findall(r"Lasting id: (\S+)", hidden_open)
        async with _client(store, mill.PUPILS) as client:
            found = await _call(client, "agrag_search", query=_QUESTION)
            groups = [group.split(".")[0] for group in found.split("\n\n")[1:]]
            await _refusal(client, "agrag_search", query=_QUESTION, target="text")
            found += await _call(
                client, "agrag_search", query=_QUESTION, target="passages"
            )
            ids = _ids(found)
            foreign = f"E1{'z' * 4}"
            opened = await _call(
                client,
                "agrag_open",
                ids=[ids[0], "nonsense", foreign, hidden_lasting, *ids[1:]],
            )
            listed = await _call(client, "agrag_list_neighbors", ids=ids)
            sources = re.findall(r"Lasting id: (\S+)", opened)
            again = await _call(client, "agrag_open", ids=sources)
            people = await _call(
                client, "agrag_search", query="Ana Dov", target="entities"
            )
            start = re.search(r"(?m)^(E\w+)  Ana\b", people)
            end = re.search(r"(?m)^(E\w+)  Dov\b", people)
            assert start is not None and end is not None
            path = await _call(client, "agrag_find_path", start=start[1], end=end[1])

        assert {item[0] for item in ids} == set("ERCSPD")
        assert groups == ["Entities", "Relationships", "Claims"]
        assert opened.count("Not opened.") == 3
        assert "The mill wheel is cracked." in opened
        assert "Not opened" not in listed + again
        assert len(sources) == len(_ids(found, "SP"))
        assert "TRUSTS" in path
        assert not [w for w in _HIDDEN if w in found + opened + listed + again + path]

    async def test_a_failed_passage_search_leaves_the_graph_usable(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """Claims are still found, the failed search is named, and a partial add reads.

        A document whose add stopped partway keeps the passages it saved. They are
        searchable and open whole, and nothing of the unsaved part shows.
        """
        broken = _NoPassageIndex(store)
        async with _client(broken) as client:
            graph_only = await _call(client, "agrag_search", query=_QUESTION)
            alone = await _refusal(
                client, "agrag_search", query=_QUESTION, target="passages"
            )

        assert "Every search ran" in graph_only
        assert "The mill wheel is cracked." in graph_only
        assert "Nothing is known" in alone

        stopped = await Graph.open(
            schema=mill.SCHEMA,
            graph_store=store,
            embedder=_StopsAtMarker(),
            extractor=mill.ScriptedExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=400),
        )
        with pytest.raises(RuntimeError, match="embedder unavailable"):
            await stopped.add(documents=[make_document(_PARTLY, _PARTLY_TEXT)])
        run = await stopped.document_run_status(_PARTLY)
        assert run is not None
        assert run.chunks_done > 0 and run.chunks_left == 1
        async with _client(store, _PARTLY) as client:
            partial_search = await _call(
                client, "agrag_search", query="harbour lamp dusk", target="passages"
            )
            partial_ids = _ids(partial_search, "P")
            partial_open = await _call(client, "agrag_open", ids=partial_ids[:1])
            assert "Status: Every search ran." in partial_search
            assert "Harbour lamp 0 was lit" in partial_search
            assert "repaired afterwards" not in partial_search
            assert "Original text." in partial_open
            assert "Status: Complete." in partial_open
            assert "Harbour lamp 0 was lit" in partial_open
            search_line = partial_search.split("\n", 1)[0]
            open_line = partial_open.split("\n", 1)[0]
            assert "Not fully saved: D" in search_line
            assert len(_ids(search_line, "D")) == 1
            assert "Not fully saved: D" in open_line
            resumed = await Graph.open(
                schema=mill.SCHEMA,
                graph_store=store,
                embedder=BagOfWordsEmbedder(),
                extractor=mill.ScriptedExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
                chunker=Chunker(size=400),
            )
            await resumed.resume_document_runs(document_key=_PARTLY)
            resumed_search = await _call(
                client,
                "agrag_search",
                query="harbour lamp was repaired afterwards",
                target="passages",
            )
            assert "Not fully saved" not in resumed_search
            assert "repaired afterwards" in resumed_search
            reopened = await _call(client, "agrag_open", ids=partial_ids[:1])
            assert "Not fully saved" not in reopened
            assert "Harbour lamp 0 was lit" in reopened
        racing_settings = McpServerSettings(
            profile="retrieval-memory",
            scope_document_keys=",".join(sorted(mill.OPEN_SCOPE)),
            read_only=False,
        )
        racing = build_server(store, _ReadyAfterOneEmbed(), racing_settings)
        async with Client(racing) as client:
            raced = await _refusal(
                client, "agrag_search", query=_QUESTION, target="passages"
            )
        assert "still preparing" in raced
        assert "a part of the search failed" not in raced
        graph_racing = build_server(store, _ReadyAfterOneEmbed(), racing_settings)
        async with Client(graph_racing) as client:
            graph_raced = await _call(
                client, "agrag_search", query=_QUESTION, target="graph"
            )
        assert "still preparing" in graph_raced
        assert "a part of the search failed" not in graph_raced

    async def test_small_replies_join_to_the_large_one(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """At 4000 bytes, the guide and each diary line come back whole and once."""
        await graph.add(documents=[make_document(_DIARY, _DIARY_TEXT)])
        async with _client(store, _DIARY, max_reply_bytes=4000) as client:
            guide = await _all_pages(client, "agrag_get_started")
            text = await _call(
                client, "agrag_search", query="Brücke Fluß", target="passages"
            )
            diary = next(i for i in _ids(text, "D") if f"diary [{i}]" in text)
            record = await _all_pages(client, "agrag_open", ids=[diary])
            passages = await _all_pages(
                client, "agrag_open", ids=_ids("\n".join(record), "P")
            )

        assert len(guide) > 1
        assert "THIS IS NOT THE END. " in guide[0]
        assert max(len(page.encode()) for page in [*guide, *record, *passages]) <= 4000
        skill = Path(agrag.evidence.__file__).parent / _GUIDE_FILE
        body = skill.read_text(encoding="utf-8").partition("\n---\n")[2].strip()
        assert _joined(guide, whole_starts=True).count(body) == 1
        joined = _joined(passages, whole_starts=False)
        for line in _DIARY_TEXT.split("\n\n"):
            assert joined.count(line) == 1

    async def test_a_changed_document_ends_the_ids_and_cursors(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """The next call says so, and no old id names another record."""
        async with _client(store, max_reply_bytes=4000) as client:
            [cursor] = _cursors(await _call(client, "agrag_get_started"))
            found = await _call(client, "agrag_search", query=_QUESTION)
            old = _ids(found)[:8]
            await graph.add(documents=[make_document(_DIARY, "Nobody came.")])
            unchanged = await _call(client, "agrag_open", ids=old)
            await graph.update(mill.NOTES, text=f"{mill.CRACKED} Ren Hale is away.")
            changed = await _call(client, "agrag_open", ids=old)
            ended = await _refusal(client, "agrag_get_started", cursor=cursor)
            fresh = await _call(client, "agrag_search", query=_QUESTION)
            opened = await _call(client, "agrag_open", ids=_ids(fresh)[:8])

        assert "Not opened" not in unchanged
        assert "This changed since your last call" in changed
        assert changed.count("not of the current view") == len(old)
        assert "Repeat the first call without a cursor" in ended
        assert not set(_ids(fresh)) & set(old)
        assert "Not opened" not in opened

    async def test_a_misused_cursor_says_what_to_do(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """A cursor stands alone, on its own tool and in its own session."""
        async with _client(store, max_reply_bytes=4000) as client:
            guide = await _call(client, "agrag_get_started")
            [cursor] = _cursors(guide)
            other_tool = await _refusal(client, "agrag_open", cursor=cursor)
            both = await _refusal(client, "agrag_search", query="lamp", cursor=cursor)
            nothing = await _refusal(client, "agrag_find_path", start="E1")
        async with _client(store) as client:
            other_session = await _refusal(client, "agrag_get_started", cursor=cursor)

        assert "belongs to another tool" in other_tool
        assert "Give the cursor alone" in both
        assert "Give start and end" in nothing
        assert "Repeat the first call without a cursor" in other_session
