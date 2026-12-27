"""Run a stdio proxy or owner with deterministic embeddings and model preparation."""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

import anyio

from agrag.mcp_server.owner.proxy import run_proxy


if TYPE_CHECKING:
    from agrag.embedding.readiness import ModelReadiness


_THIS_FILE = Path(__file__).resolve()
_RESUME_KEY = "notes/recovery.txt"


def _prepare_model() -> ModelReadiness:
    """Prepare a tiny artifact with a controllable download."""
    from agrag.embedding.readiness import (  # noqa: PLC0415
        ModelArtifact,
        ModelReadiness,
        prepare_embedding_model,
    )
    from agrag.embedding.settings import EmbeddingSettings  # noqa: PLC0415

    folder_name = os.environ.get("AGRAG_TEST_MODEL_DIR")
    if folder_name is None:
        return ModelReadiness(state="ready")

    folder = Path(folder_name)
    (folder / "owner.pid").write_text(str(os.getpid()), encoding="utf-8")
    mode = os.environ.get("AGRAG_TEST_MODEL_MODE", "release")

    def download(_artifact: ModelArtifact, destination: Path) -> None:
        """Write the fixture after release or raise the configured transfer error."""
        (folder / "downloading").touch()
        if mode == "fail":
            raise OSError("fixture transfer failed")
        if mode == "timed":
            threading.Event().wait(3)
        else:
            deadline = monotonic() + (0.5 if mode == "timeout" else 12)
            while not (folder / "release").exists():
                if monotonic() >= deadline:
                    raise TimeoutError("fixture transfer timed out")
                threading.Event().wait(0.02)
        if mode == "fail_on_release":
            raise OSError("fixture transfer failed")
        (destination / "config.json").write_text("{}", encoding="utf-8")

    return prepare_embedding_model(
        EmbeddingSettings(cache_folder=str(folder / "cache")),
        artifact=ModelArtifact("fixture", "test/model", "revision", {"config.json": 2}),
        downloader=download,
        retry_delay_seconds=0,
    )


async def _leave_unfinished_run() -> None:
    """Exit after the first chunk commits through the Python API."""
    from agrag.graphdb import build_graph_store  # noqa: PLC0415
    from agrag.ingestion.graph import Graph  # noqa: PLC0415
    from agrag.ingestion.settings import (  # noqa: PLC0415
        CutoverJobSettings,
        ExtractionSettings,
    )
    from agrag.schema.loader import load_schema  # noqa: PLC0415
    from tests.integration.retrieval.evidence._corpus import (  # noqa: PLC0415
        BagOfWordsEmbedder,
        make_document,
    )

    graph: Graph | None = None

    class InterruptingEmbedder(BagOfWordsEmbedder):
        """Exit as soon as the next chunk needs embedding after a commit."""

        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            if graph is not None:
                status = await graph.document_run_status(_RESUME_KEY)
                if status is not None and status.chunks_done:
                    os._exit(23)
            return await super().embed(texts)

    store = build_graph_store("relate")
    graph = await Graph.open(
        schema=load_schema("default"),
        graph_store=store,
        embedder=InterruptingEmbedder(),
        extraction_settings=ExtractionSettings(client_work=True),
        cutover_settings=CutoverJobSettings(lease_ttl_seconds=1),
    )
    try:
        text = "\n\n".join(
            f"Entry {index}. The lighthouse logged ferry signals. " * 80
            for index in range(8)
        )
        await graph.add(documents=[make_document(_RESUME_KEY, text)])
    finally:
        await graph.close()


def main() -> None:
    """Run the requested role, and pass the test owner command to the proxy."""
    arguments = sys.argv[1:]
    if arguments[:1] == ["owner"]:
        from agrag.mcp_server.owner.layout import OWNER_PROTOCOL_VERSION  # noqa: PLC0415
        from agrag.mcp_server.owner.serve import run_owner_process  # noqa: PLC0415
        from tests.integration.retrieval.evidence._corpus import (  # noqa: PLC0415
            BagOfWordsEmbedder,
        )

        class PausedEmbedder(BagOfWordsEmbedder):
            """Pause once a schema write asks for its placement probe."""

            probes = 0
            model = os.environ.get("AGRAG_TEST_EMBEDDING_MODEL", "bag-of-words")

            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                pause = os.environ.get("AGRAG_TEST_PAUSE_WRITE")
                if pause and texts == ["agrag embedding identity probe"]:
                    self.probes += 1
                    if self.probes == 2:
                        folder = Path(pause)
                        (folder / "writing").touch()
                        with anyio.fail_after(10):
                            while not (folder / "finish-write").exists():
                                await anyio.sleep(0.02)
                return await super().embed(texts)

        async def on_idle(boundary: str) -> None:
            """Hold one selected idle boundary until the test releases it."""
            folder_name = os.environ.get("AGRAG_TEST_IDLE_DIR")
            if folder_name is None or boundary != os.environ.get("AGRAG_TEST_IDLE_AT"):
                return
            folder = Path(folder_name)
            (folder / "idle-boundary").touch()
            with anyio.fail_after(8):
                while not (folder / "finish-idle").exists():
                    await anyio.sleep(0.02)

        version = int(arguments[1]) if len(arguments) > 1 else OWNER_PROTOCOL_VERSION
        run_owner_process(
            PausedEmbedder(),
            prepare_model=_prepare_model,
            protocol_version=version,
            on_idle=on_idle,
        )
        return
    if sys.argv[1:] == ["interrupt-run"]:
        anyio.run(_leave_unfinished_run)
        return
    proxy_version = os.environ.get("AGRAG_TEST_PROXY_PROTOCOL")
    command = [sys.executable, str(_THIS_FILE), "owner"]
    if arguments[:1] == ["cli"]:
        # The server command with its own arguments, on the test owner.
        from functools import partial  # noqa: PLC0415
        from unittest.mock import patch  # noqa: PLC0415

        from agrag.mcp_server import __main__ as server_command  # noqa: PLC0415
        from agrag.mcp_server.owner import proxy  # noqa: PLC0415

        sys.argv = ["agrag-mcp", *arguments[1:]]
        with patch.object(proxy, "run_proxy", partial(run_proxy, command)):
            server_command.main()
        return
    if proxy_version is None:
        anyio.run(run_proxy, command)
    else:
        from functools import partial  # noqa: PLC0415

        command.append(proxy_version)
        anyio.run(partial(run_proxy, command, protocol_version=int(proxy_version)))


if __name__ == "__main__":
    main()
