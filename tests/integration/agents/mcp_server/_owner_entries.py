"""Run a stdio proxy or owner with deterministic embeddings and model preparation."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

import anyio

from agrag.mcp_server.owner.proxy import run_proxy


if TYPE_CHECKING:
    from agrag.embedding.readiness import ModelReadiness


_THIS_FILE = Path(__file__).resolve()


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
        (destination / "config.json").write_text("{}", encoding="utf-8")

    return prepare_embedding_model(
        EmbeddingSettings(cache_folder=str(folder / "cache")),
        artifact=ModelArtifact("fixture", "test/model", "revision", {"config.json": 2}),
        downloader=download,
        retry_delay_seconds=0,
    )


def main() -> None:
    """Run the requested role, and pass the test owner command to the proxy."""
    if sys.argv[1:] == ["owner"]:
        from agrag.mcp_server.owner.serve import run_owner_process  # noqa: PLC0415
        from tests.integration.retrieval.evidence._corpus import (  # noqa: PLC0415
            BagOfWordsEmbedder,
        )

        run_owner_process(BagOfWordsEmbedder(), prepare_model=_prepare_model)
        return
    anyio.run(run_proxy, [sys.executable, str(_THIS_FILE), "owner"])


if __name__ == "__main__":
    main()
