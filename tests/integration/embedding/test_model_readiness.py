"""Embedding model preparation: one shared download, verified publish and warm starts.

The tests use a local fake artifact and a fake downloader, so no model is fetched.
"""

import hashlib
import multiprocessing
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest

from agrag.embedding import readiness
from agrag.embedding.readiness import (
    ModelArtifact,
    ModelReadiness,
    embedding_model_state,
    prepare_embedding_model,
)
from agrag.embedding.settings import EmbeddingSettings
from agrag.mcp_server.setup_command import main as setup_main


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


def _recording_downloader(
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


def _prepare_in_child(
    cache_folder: str, log_path: Path, start: Barrier, results: Queue
) -> None:
    """Prepare the fake artifact in a separate process and report its state.

    Every download appends its revision to ``log_path``, so the parent can count
    the downloads across processes.
    """
    fake_downloader = _recording_downloader([], delay=0.3)

    def logging_downloader(artifact: ModelArtifact, destination: Path) -> None:
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"{artifact.revision}\n")
        fake_downloader(artifact, destination)

    start.wait()
    readiness = prepare_embedding_model(
        EmbeddingSettings(cache_folder=cache_folder),
        artifact=FAKE_ARTIFACT,
        downloader=logging_downloader,
    )
    results.put(readiness.state)


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the working directory and environment free of project settings."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EMBEDDING_MODEL_NAME", raising=False)
    monkeypatch.delenv("EMBEDDING_CACHE_FOLDER", raising=False)


def _settings(tmp_path: Path) -> EmbeddingSettings:
    """Return default embedder settings whose cache lives under the test folder."""
    return EmbeddingSettings(cache_folder=str(tmp_path / "models"))


class TestPrepareEmbeddingModel:
    """Concurrent, corrupt and warm preparation of the embedding model artifact."""

    def test_setup_reports_progress_during_the_download(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Setup writes to stdout before downloading and after verification."""
        monkeypatch.setenv("EMBEDDING_CACHE_FOLDER", str(tmp_path / "models"))
        monkeypatch.setattr("shutil.which", lambda *args, **kwargs: "/bin/tool")
        fake_downloader = _recording_downloader([])
        download_output: list[str] = []
        completed_output: list[str] = []

        def download(artifact: ModelArtifact, destination: Path) -> None:
            """Capture stdout before writing any model files."""
            download_output.append(capsys.readouterr().out)
            fake_downloader(artifact, destination)

        def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            """Succeed without installing a tool or changing client settings."""
            if argv[:3] == ["uv", "tool", "dir"]:
                completed_output.append(capsys.readouterr().out)
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(
            readiness,
            "prepare_embedding_model",
            partial(
                prepare_embedding_model, artifact=FAKE_ARTIFACT, downloader=download
            ),
        )

        assert setup_main(["setup", "codex"], run=run) == 0

        model_name = _settings(tmp_path).model_name
        assert len(download_output) == 1
        assert model_name in download_output[0]
        assert len(completed_output) == 1
        assert model_name in completed_output[0]
        assert (
            embedding_model_state(_settings(tmp_path), artifact=FAKE_ARTIFACT).state
            == "ready"
        )

    def test_concurrent_prepares_download_once(self, tmp_path: Path) -> None:
        """Two callers for one revision share one download; the second sees ready."""
        downloads: list[str] = []
        settings = _settings(tmp_path)
        barrier = threading.Barrier(2)
        downloader = _recording_downloader(downloads, delay=0.3)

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

    def test_separate_processes_download_once(self, tmp_path: Path) -> None:
        """Two processes share one download; each one reports ready."""
        log_path = tmp_path / "downloads.log"
        context = multiprocessing.get_context("spawn")
        start = context.Barrier(2, timeout=120)
        results = context.Queue()
        processes = [
            context.Process(
                target=_prepare_in_child,
                args=(str(tmp_path / "models"), log_path, start, results),
            )
            for _ in range(2)
        ]

        for process in processes:
            process.start()
        states = [results.get(timeout=120) for _ in processes]
        for process in processes:
            process.join(timeout=120)

        assert [process.exitcode for process in processes] == [0, 0]
        assert log_path.read_text(encoding="utf-8").splitlines() == [
            FAKE_ARTIFACT.revision
        ]
        assert states == ["ready", "ready"]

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
        """A bad file uses all 3 attempts in total, then is reported failed by name."""
        downloads: list[str] = []
        settings = _settings(tmp_path)

        readiness = prepare_embedding_model(
            settings,
            artifact=FAKE_ARTIFACT,
            downloader=_recording_downloader(downloads, corrupt=corrupt),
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
                settings,
                artifact=FAKE_ARTIFACT,
                downloader=_recording_downloader(first),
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
            model_name="BAAI/bge-small-en-v1.5",
            cache_folder=str(tmp_path / "models"),
        )

        readiness = prepare_embedding_model(settings, downloader=_refusing_downloader)

        assert readiness == ModelReadiness(state="ready")
        assert embedding_model_state(settings) == ModelReadiness(state="ready")


class TestEmbeddingModelState:
    """The readiness state before, during and after a download."""

    def test_undownloaded_model_reports_preparing(self, tmp_path: Path) -> None:
        """Before the first download nothing has failed, so the state is preparing."""
        readiness = embedding_model_state(_settings(tmp_path), artifact=FAKE_ARTIFACT)

        assert readiness == ModelReadiness(
            state="preparing", cause="not downloaded yet"
        )

    def test_download_in_progress_reports_preparing(self, tmp_path: Path) -> None:
        """A worker holding the download lock is reported as preparing."""
        settings = _settings(tmp_path)
        download_started = threading.Event()
        release_download = threading.Event()
        fake_downloader = _recording_downloader([])

        def paused_downloader(artifact: ModelArtifact, destination: Path) -> None:
            download_started.set()
            release_download.wait(timeout=60)
            fake_downloader(artifact, destination)

        worker = threading.Thread(
            target=prepare_embedding_model,
            args=(settings,),
            kwargs={"artifact": FAKE_ARTIFACT, "downloader": paused_downloader},
        )
        worker.start()
        try:
            assert download_started.wait(timeout=60)
            readiness = embedding_model_state(settings, artifact=FAKE_ARTIFACT)
        finally:
            release_download.set()
            worker.join()

        assert readiness == ModelReadiness(state="preparing")
        assert embedding_model_state(settings, artifact=FAKE_ARTIFACT) == (
            ModelReadiness(state="ready")
        )
