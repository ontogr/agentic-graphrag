"""Integration tests for the retrieval profile over an in-memory MCP client.

A client gets five read-only tools and works with the ids in their replies, as an
agent does. The mill has a document that the scope leaves out.
"""

import re
from collections.abc import AsyncGenerator, Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client

import agrag.mcp_server
from agrag.chunking import Chunker
from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.embedding.base import EmbeddingUnavailableError
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import graph_server, text_of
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
    Path(agrag.mcp_server.__file__).parent
    / "retrieval_skills"
    / "agrag-retrieval"
    / "SKILL.md"
)
# Names and words that appear only in documents outside the scope.
_HIDDEN = ("Ira Moss", "bought")
_DIARY = "mill://diary"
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
    """Return a client of a retrieval server that serves the open documents."""
    keys = ",".join(sorted({*mill.OPEN_SCOPE, *more}))
    return Client(
        graph_server(
            store, **{"profile": "retrieval", "scope_document_keys": keys, **settings}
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


def _guide_status(pages: list[str]) -> None:
    """Check the status lines that a caller reads in the pages of the guide."""
    for number, page in enumerate(pages, 1):
        head = page.split("\n\n", 1)[0]
        if number < len(pages):
            [cursor] = _cursors(head)
            call = f'agrag_get_started with {{"cursor": "{cursor}"}}'
            closing = page.rsplit("\n\n", 1)[1]
            assert "Status: NOT FINISHED." in head
            assert closing.startswith("THIS IS NOT THE END. Lines ")
            assert call in head and call in closing
        elif len(pages) > 1:
            last = "Status: Complete. This was the last part of the guide and schema."
            assert last in head
            assert "NOT THE END" not in page
        else:
            assert "Status: Complete." in head.split("\n")
            words = ("NOT FINISHED", "NOT THE END", "last part")
            assert not any(word in page for word in words)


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


class TestRetrievalProfile:
    """Five tools answer from the graph, and say what they could not do."""

    async def test_the_menu_is_five_read_only_tools(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """Nothing in this profile writes, and the first call is announced."""
        async with _client(store) as client:
            tools = (await client.list_tools()).tools
            instructions = client.instructions or ""

        assert {tool.name for tool in tools} == _TOOLS
        assert len(tools) == len(_TOOLS)
        assert all(
            tool.annotations is not None and tool.annotations.read_only_hint
            for tool in tools
        )
        assert len(instructions.split("\n")[0]) <= 250
        assert "agrag_get_started" in instructions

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
        async with _client(store, mill.PUPILS) as client:
            found = await _call(client, "agrag_search", query=_QUESTION)
            found += await _call(
                client, "agrag_search", query=_QUESTION, target="passages"
            )
            ids = _ids(found)
            foreign = f"E1{'z' * 4}"
            opened = await _call(
                client, "agrag_open", ids=[ids[0], "nonsense", foreign, *ids[1:]]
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
        assert opened.count("Not opened.") == 2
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

        async with _client(broken, profile="full") as client:
            connected = await _call(client, "agrag_search", query=_QUESTION)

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
        racing = build_server(
            store,
            _ReadyAfterOneEmbed(),
            McpServerSettings(
                profile="retrieval",
                scope_document_keys=",".join(sorted(mill.OPEN_SCOPE)),
                read_only=False,
            ),
        )
        async with Client(racing) as client:
            raced = await _refusal(
                client, "agrag_search", query=_QUESTION, target="passages"
            )
        assert "still preparing" in raced
        assert "a part of the search failed" not in raced
        assert "The mill wheel is cracked." in connected
        assert "Every search ran" in connected

    async def test_small_replies_join_to_the_large_one(
        self, store: GraphStore, graph: Graph
    ) -> None:
        """Long text of many bytes for each character is neither cut nor repeated."""
        await graph.add(documents=[make_document(_DIARY, _DIARY_TEXT)])
        answers, found_rows = [], []
        for size in (4000, 900000):
            async with _client(store, _DIARY, max_reply_bytes=size) as client:
                guide = await _all_pages(client, "agrag_get_started")
                _guide_status(guide)
                assert (len(guide) > 1) is (size == 4000)
                found = await _call(client, "agrag_search", query="Brücke Fluß")
                text = await _call(
                    client, "agrag_search", query="Brücke Fluß", target="passages"
                )
                diary = next(i for i in _ids(text, "D") if f"diary [{i}]" in text)
                searches = [found, text]
                for reply in searches:
                    searches += [
                        await _call(client, "agrag_search", cursor=cursor)
                        for cursor in _cursors(reply)
                    ]
                record = await _all_pages(client, "agrag_open", ids=[diary])
                passages = await _all_pages(
                    client, "agrag_open", ids=_ids("\n".join(record), "P")
                )
            rows = re.findall(r"(?m)^[ERCP]\d+[a-z]{4}  ", "\n".join(searches))
            assert len(rows) == len(set(rows))
            pages = [*guide, *searches, *record, *passages]
            assert max(len(page.encode()) for page in pages) <= size
            answers.append(
                [
                    # How many rows a search shows decides which number an id gets.
                    re.sub(r"\b([A-Z])\d+[a-z]{4}\b", r"\1", part)
                    for part in (
                        _joined(guide, whole_starts=True),
                        _joined(record, whole_starts=False),
                        _joined(passages, whole_starts=False),
                    )
                ]
            )
            found_rows.append(len(rows))
        assert found_rows[0] == found_rows[1]
        assert answers[0] == answers[1]
        assert "灯台の光は消えなかった。" in answers[0][2]
        async with _client(
            store, _DIARY, max_reply_bytes=4000, max_response_chars=1000
        ) as client:
            small_limit = await _all_pages(client, "agrag_get_started")
            small_search = await _call(client, "agrag_search", query="Brücke Fluß")
        assert "Status: Every search ran." in small_search
        assert (
            re.sub(
                r"\b([A-Z])\d+[a-z]{4}\b",
                r"\1",
                _joined(small_limit, whole_starts=True),
            )
            == answers[0][0]
        )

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
