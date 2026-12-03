"""Prepare the default embedding model artifact and report whether it is ready."""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Literal

from pydantic import BaseModel

from agrag.embedding.settings import EmbeddingSettings


GRANITE_MODEL = "ibm-granite/granite-embedding-small-english-r2"

_ATTEMPTS = 3
_RETRY_DELAY_SECONDS = 2.0


@dataclass(frozen=True)
class ModelArtifact:
    """A pinned set of model files published under one revision.

    Attributes:
        name: The cache folder key. Artifacts with different files or encodings
            need different names, so they never share a snapshot.
        repo_id: The Hugging Face repository the files come from.
        revision: The commit of ``repo_id`` the files are pinned to.
        file_sizes: Expected size in bytes of each required file, keyed by its
            path inside the snapshot. JSON files must also parse.
        file_sha256: Expected SHA-256 digests for some files. A download checks
            them before it is published. A warm start checks sizes and JSON only.
    """

    name: str
    repo_id: str
    revision: str
    file_sizes: Mapping[str, int]
    file_sha256: Mapping[str, str] = field(default_factory=dict)


GRANITE_ARTIFACT = ModelArtifact(
    name="granite-fp16",
    repo_id="onnx-community/granite-embedding-small-english-r2-ONNX",
    revision="1dc7835ba0cb9c76a3618d0bf0c427c97671b3c8",
    file_sizes={
        "config.json": 1526,
        "onnx/model_fp16.onnx": 200792,
        "onnx/model_fp16.onnx_data": 97402880,
        "special_tokens_map.json": 694,
        "tokenizer.json": 2128614,
        "tokenizer_config.json": 20839,
    },
    file_sha256={
        "onnx/model_fp16.onnx": (
            "ee200de55cb2f94e858aabca54be7697a9c0805a14c858ee26ad0922b05f57d7"
        ),
        "onnx/model_fp16.onnx_data": (
            "28d16e29cd623f25cc6fa0968700c5bc31036466091a5fa06d1353c1777f050e"
        ),
    },
)

Downloader = Callable[[ModelArtifact, Path], None]


class ModelReadiness(BaseModel):
    """The state of the embedding model artifact.

    Attributes:
        state: ``preparing`` while a download holds the lock or before the
            first download, ``ready`` when a verified snapshot is cached, or
            ``failed`` after a preparation whose attempts all failed.
        cause: Why the artifact is not ready. Set when ``state`` is ``failed``,
            and ``not downloaded yet`` when ``state`` is ``preparing`` before
            the first download.
    """

    state: Literal["preparing", "ready", "failed"]
    cause: str | None = None


class ModelPreparationError(RuntimeError):
    """The embedding model artifact could not be downloaded and verified."""


def prepare_embedding_model(
    settings: EmbeddingSettings,
    *,
    artifact: ModelArtifact = GRANITE_ARTIFACT,
    downloader: Downloader | None = None,
    retry_delay_seconds: float = _RETRY_DELAY_SECONDS,
) -> ModelReadiness:
    """Download and verify the embedding model if the cache lacks it.

    Blocks until the artifact is ready or the attempts are used up. Callers in
    async code run it in a worker thread. Concurrent callers, in this process or
    another, share one download: a cross-process lock per artifact and revision
    makes the others wait and then find the verified snapshot.

    Models without a managed artifact return ``ready`` without downloading.
    FastEmbed fetches those on first use.

    Args:
        settings: Embedder settings. ``cache_folder`` selects where the managed
            artifact is stored.
        artifact: The pinned files to fetch and verify.
        downloader: Writes the artifact's files into an empty directory. None
            fetches them from the Hugging Face Hub.
        retry_delay_seconds: Pause between failed attempts.

    Returns:
        ``ready`` once a verified snapshot is published, or ``failed`` with the
        cause of the last attempt after 3 attempts in total.
    """
    if settings.model_name != GRANITE_MODEL:
        return ModelReadiness(state="ready")
    try:
        _ensure_snapshot(
            settings,
            artifact=artifact,
            downloader=downloader or _download_from_hub,
            retry_delay_seconds=retry_delay_seconds,
        )
    except (OSError, ModelPreparationError) as error:
        return ModelReadiness(state="failed", cause=str(error))
    return ModelReadiness(state="ready")


def embedding_model_state(
    settings: EmbeddingSettings, *, artifact: ModelArtifact = GRANITE_ARTIFACT
) -> ModelReadiness:
    """Report whether the embedding model is ready, without downloading.

    Args:
        settings: Embedder settings. See ``prepare_embedding_model``.
        artifact: The pinned files the cache must hold.

    Returns:
        ``ready`` when the cached snapshot verifies. ``preparing`` while a worker
        holds the download lock, or with the cause ``not downloaded yet`` when
        nothing is downloaded and no failure is recorded. ``failed`` with the
        cause of the last failed preparation when a failure is recorded.
        Models without a managed artifact are always ``ready``.
    """
    if settings.model_name != GRANITE_MODEL:
        return ModelReadiness(state="ready")
    if _is_valid_snapshot(_snapshot_dir(settings, artifact), artifact):
        return ModelReadiness(state="ready")
    if _lock_is_held(_lock_path(settings, artifact)):
        return ModelReadiness(state="preparing")
    marker = _failure_marker(settings, artifact)
    if marker.is_file():
        return ModelReadiness(state="failed", cause=marker.read_text(encoding="utf-8"))
    return ModelReadiness(state="preparing", cause="not downloaded yet")


def embedding_model_snapshot(settings: EmbeddingSettings) -> Path:
    """Return the verified snapshot directory of the default embedding model.

    Downloads the artifact when the cache lacks it. Blocks, so call it from a
    worker thread.

    Args:
        settings: Embedder settings with the default model.

    Returns:
        The directory holding the verified model files.

    Raises:
        ModelPreparationError: All 3 attempts in total failed, or the model has
            no managed artifact.
    """
    if settings.model_name != GRANITE_MODEL:
        raise ModelPreparationError(f"no managed download for {settings.model_name}")
    return _ensure_snapshot(
        settings,
        artifact=GRANITE_ARTIFACT,
        downloader=_download_from_hub,
        retry_delay_seconds=_RETRY_DELAY_SECONDS,
    )


def _cache_root(settings: EmbeddingSettings) -> Path:
    """Return the folder that holds downloaded embedding models."""
    if settings.cache_folder:
        return Path(settings.cache_folder)
    cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return cache_home / "agrag" / "models"


def _artifact_dir(settings: EmbeddingSettings, artifact: ModelArtifact) -> Path:
    """Return the folder that holds every revision of one artifact."""
    return _cache_root(settings) / artifact.name


def _snapshot_dir(settings: EmbeddingSettings, artifact: ModelArtifact) -> Path:
    """Return the published snapshot folder for one artifact revision."""
    return _artifact_dir(settings, artifact) / artifact.revision


def _lock_path(settings: EmbeddingSettings, artifact: ModelArtifact) -> Path:
    """Return the lock file shared by every process preparing one revision."""
    return _artifact_dir(settings, artifact) / f"{artifact.revision}.lock"


def _failure_marker(settings: EmbeddingSettings, artifact: ModelArtifact) -> Path:
    """Return the file that records the last failed preparation of one revision."""
    return _artifact_dir(settings, artifact) / f"{artifact.revision}.failed"


def _ensure_snapshot(
    settings: EmbeddingSettings,
    *,
    artifact: ModelArtifact,
    downloader: Downloader,
    retry_delay_seconds: float,
) -> Path:
    """Return the verified snapshot, downloading it under the lock if needed.

    Files are written to a staging folder and checked before the folder is
    renamed into place, so a reader never sees a partial snapshot.

    Raises:
        ModelPreparationError: Every attempt failed. The message is the last cause.
    """
    snapshot = _snapshot_dir(settings, artifact)
    if _is_valid_snapshot(snapshot, artifact):
        return snapshot
    artifact_dir = _artifact_dir(settings, artifact)
    marker = _failure_marker(settings, artifact)
    with _exclusive_lock(_lock_path(settings, artifact)):
        if _is_valid_snapshot(snapshot, artifact):
            return snapshot
        if snapshot.exists():
            shutil.rmtree(snapshot)
        for stale in artifact_dir.glob(f".{artifact.revision}-*"):
            shutil.rmtree(stale, ignore_errors=True)
        cause = ""
        for attempt in range(_ATTEMPTS):
            staging = Path(
                tempfile.mkdtemp(prefix=f".{artifact.revision}-", dir=artifact_dir)
            )
            try:
                downloader(artifact, staging)
                _verify_snapshot(staging, artifact, check_hashes=True)
            except Exception as error:  # noqa: BLE001
                # Any failure of the transfer is retried, including network
                # errors that are not OSError subclasses.
                cause = f"{type(error).__name__}: {error}"
                shutil.rmtree(staging, ignore_errors=True)
                if attempt + 1 < _ATTEMPTS:
                    time.sleep(retry_delay_seconds)
                continue
            staging.replace(snapshot)
            marker.unlink(missing_ok=True)
            return snapshot
        message = (
            f"{artifact.repo_id} at {artifact.revision} failed after {_ATTEMPTS} "
            f"attempts: {cause}"
        )
        marker.write_text(message, encoding="utf-8")
    raise ModelPreparationError(message)


def _verify_snapshot(
    snapshot: Path, artifact: ModelArtifact, *, check_hashes: bool
) -> None:
    """Check that every required file exists with its pinned size and parses.

    Args:
        snapshot: The folder to check.
        artifact: The pinned file sizes and digests.
        check_hashes: Whether to hash the files that have a pinned digest. Hashing
            reads every byte, so warm starts skip it.

    Raises:
        ValueError: A file is missing, has the wrong size or digest, or is not
            valid JSON.
    """
    for name, size in artifact.file_sizes.items():
        path = snapshot / name
        if not path.is_file():
            raise ValueError(f"{name} is missing")
        actual = path.stat().st_size
        if actual != size:
            raise ValueError(f"{name} has {actual} bytes, expected {size}")
        if name.endswith(".json"):
            try:
                json.loads(path.read_bytes())
            except ValueError as error:
                raise ValueError(f"{name} is not valid JSON") from error
        expected_digest = artifact.file_sha256.get(name)
        if check_hashes and expected_digest is not None:
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            if digest != expected_digest:
                raise ValueError(f"{name} does not match its pinned SHA-256")


def _is_valid_snapshot(snapshot: Path, artifact: ModelArtifact) -> bool:
    """Return whether a published snapshot exists and passes the warm-start check."""
    if not snapshot.is_dir():
        return False
    try:
        _verify_snapshot(snapshot, artifact, check_hashes=False)
    except (OSError, ValueError):
        return False
    return True


def _download_from_hub(artifact: ModelArtifact, destination: Path) -> None:
    """Fetch the artifact's files from the Hugging Face Hub into destination."""
    from huggingface_hub import hf_hub_download  # noqa: PLC0415

    # A snapshot download joins its thread pool during interpreter shutdown.
    for filename in artifact.file_sizes:
        hf_hub_download(
            artifact.repo_id,
            filename,
            revision=artifact.revision,
            local_dir=str(destination),
            token=False,
        )


@contextmanager
def _exclusive_lock(lock_path: Path) -> Generator[None]:
    """Hold an exclusive OS lock on ``lock_path`` until the block exits."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        _acquire(handle, blocking=True)
        try:
            yield
        finally:
            _release(handle)


def _lock_is_held(lock_path: Path) -> bool:
    """Return whether another holder has the lock, without waiting for it."""
    if not lock_path.is_file():
        return False
    with lock_path.open("a+b") as handle:
        if not _acquire(handle, blocking=False):
            return True
        _release(handle)
    return False


def _acquire(handle: IO[bytes], *, blocking: bool) -> bool:
    """Take the lock on an open file. Return False only when non-blocking and busy."""
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                if not blocking:
                    return False
                time.sleep(0.1)
                continue
            return True

    import fcntl  # noqa: PLC0415

    flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
    try:
        fcntl.flock(handle.fileno(), flags)
    except BlockingIOError:
        return False
    return True


def _release(handle: IO[bytes]) -> None:
    """Release the lock taken by ``_acquire``."""
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl  # noqa: PLC0415

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
