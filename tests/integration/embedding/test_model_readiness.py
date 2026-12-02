"""Embedding model preparation: one shared download, verified publish and warm starts.

The tests use a local fake artifact and a fake downloader, so no model is fetched.
"""

import hashlib
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agrag.embedding.readiness import (
    ModelArtifact,
    ModelReadiness,
    embedding_model_state,
    prepare_embedding_model,
)
from agrag.embedding.settings import EmbeddingSettings


FAKE_ARTIFACT = ModelArtifact(
    name="fake-fp16",
    repo_id="test-org/fake-embedder-ONNX",
    revision="0123456789abcdef0123456789abcdef01234567",
    file_sizes={
        "config.json": 2,
        "tokenizer.json": 2,
        "tokenizer_config.json": 2,
        "special_tokens_map.json": 2,
        "onnx/model_fp16.onnx": 4,
        "onnx/model_fp16.onnx_data": 4,
    },
    file_sha256={
        "onnx/model_fp16.onnx": hashlib.sha256(b"xxxx").hexdigest(),
    },
)


def _fake_downloader(
    downloads: list[str],
    *,
    delay: float = 0.0,
    corrupt: tuple[str, bytes] | None = None,
) -> Callable[[ModelArtifact, Path], None]:
    """Return a downloader that writes the fake artifact and records each call.

    Args:
        downloads: Receives the revision of every call.
        delay: Seconds each call takes, to keep two callers overlapping.
        corrupt: A file name and the bytes written in its place on every call.
    """

    def download(artifact: ModelArtifact, destination: Path) -> None:
        downloads.append(artifact.revision)
        time.sleep(delay)
        for name, size in artifact.file_sizes.items():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            content = b"{}" if name.endswith(".json") else b"x" * size
            if corrupt is not None and name == corrupt[0]:
                content = corrupt[1]
            path.write_bytes(content)

    return download


def _refusing_downloader(artifact: ModelArtifact, destination: Path) -> None:
    """Fail the test if a warm start asks for a download."""
    raise RuntimeError(f"unexpected download of {artifact.repo_id}")


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the working directory and environment free of project settings."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("EMBEDDING_CACHE_FOLDER", raising=False)


def _settings(tmp_path: Path) -> EmbeddingSettings:
    """Return default embedder settings whose cache lives under the test folder."""
    return EmbeddingSettings(cache_folder=str(tmp_path / "models"))


class TestPrepareEmbeddingModel:
    """Concurrent, corrupt and warm preparation of the embedding model artifact."""

    def test_concurrent_prepares_download_once(self, tmp_path: Path) -> None:
        """Two callers for one revision share one download; the second sees ready."""
        downloads: list[str] = []
        settings = _settings(tmp_path)
        barrier = threading.Barrier(2)
        downloader = _fake_downloader(downloads, delay=0.3)

        def prepare() -> ModelReadiness:
            barrier.wait()
            return prepare_embedding_model(
                settings, artifact=FAKE_ARTIFACT, downloader=downloader
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(prepare) for _ in range(2)]
            results = [future.result() for future in futures]

        assert len(downloads) == 1
        assert [result.state for result in results] == ["ready", "ready"]

    @pytest.mark.parametrize(
        ("corrupt", "corrupt_name"),
        [
            pytest.param(("tokenizer.json", b"{"), "tokenizer.json", id="truncated"),
            pytest.param(
                ("onnx/model_fp16.onnx", b"yyyy"),
                "onnx/model_fp16.onnx",
                id="same-size-wrong-digest",
            ),
        ],
    )
    def test_corrupt_download_is_retried_then_fails_with_its_cause(
        self,
        tmp_path: Path,
        corrupt: tuple[str, bytes],
        corrupt_name: str,
    ) -> None:
        """A bad file is retried three times, then reported failed with its name."""
        downloads: list[str] = []
        settings = _settings(tmp_path)

        readiness = prepare_embedding_model(
            settings,
            artifact=FAKE_ARTIFACT,
            downloader=_fake_downloader(downloads, corrupt=corrupt),
            retry_delay_seconds=0,
        )

        assert len(downloads) == 3
        assert readiness.state == "failed"
        assert readiness.cause is not None
        assert corrupt_name in readiness.cause
        later = embedding_model_state(settings, artifact=FAKE_ARTIFACT)
        assert later.state == "failed"
        assert later.cause == readiness.cause

    def test_warm_cache_starts_without_network(self, tmp_path: Path) -> None:
        """A verified cached snapshot is ready and makes no download call."""
        settings = _settings(tmp_path)
        first: list[str] = []
        assert (
            prepare_embedding_model(
                settings, artifact=FAKE_ARTIFACT, downloader=_fake_downloader(first)
            ).state
            == "ready"
        )
        assert len(first) == 1

        readiness = prepare_embedding_model(
            settings, artifact=FAKE_ARTIFACT, downloader=_refusing_downloader
        )

        assert readiness == ModelReadiness(state="ready")
        assert embedding_model_state(settings, artifact=FAKE_ARTIFACT) == (
            ModelReadiness(state="ready")
        )

    def test_model_without_managed_artifact_is_ready_without_download(
        self, tmp_path: Path
    ) -> None:
        """Another model is left to FastEmbed, so no download runs here."""
        settings = EmbeddingSettings(
            model="BAAI/bge-small-en-v1.5", cache_folder=str(tmp_path / "models")
        )

        readiness = prepare_embedding_model(settings, downloader=_refusing_downloader)

        assert readiness == ModelReadiness(state="ready")
        assert embedding_model_state(settings) == ModelReadiness(state="ready")
