"""Private runtime files shared by one graph owner and its stdio proxies."""

import hashlib
import os
import stat
import sys
import tempfile
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from pydantic import BaseModel


OWNER_PROTOCOL_VERSION = 3
_WINDOWS_LOCK_RETRY_SECONDS = 0.05


class Discovery(BaseModel):
    """How a proxy reaches one running owner.

    Attributes:
        endpoint: The streamable HTTP endpoint on the loopback interface.
        protocol_version: The owner protocol the owner speaks.
        package_version: The installed package version, for diagnostics.
        generation: Random id of one owner process, changed on every start.
        bearer: Token every request to the owner must present.
        pid: Operating-system id of the owner process.
    """

    endpoint: str
    protocol_version: int
    package_version: str | None = None
    generation: str
    bearer: str
    pid: int


@dataclass(frozen=True)
class OwnerLayout:
    """The files of one graph owner, in a folder private to this user."""

    directory: Path

    @property
    def discovery(self) -> Path:
        """Return the file that holds the owner's discovery record."""
        return self.directory / "discovery.json"

    @property
    def owner_lock(self) -> Path:
        """Return the file whose lock the running owner holds for its life."""
        return self.directory / "owner.lock"

    @property
    def startup_lock(self) -> Path:
        """Return the file whose lock serializes owner startup."""
        return self.directory / "startup.lock"

    @property
    def log(self) -> Path:
        """Return the file that receives the owner's log output."""
        return self.directory / "owner.log"


def owner_layout(graph_dir: Path) -> OwnerLayout:
    """Return the private folder of the owner for one canonical graph folder.

    Args:
        graph_dir: The resolved graph folder. Its hash names the owner folder.

    Raises:
        OSError: A folder on the path exists but is not private to this user.
    """
    key = hashlib.sha256(str(graph_dir).encode("utf-8")).hexdigest()[:32]
    root = _runtime_root()
    directory = root / key
    for folder in (root, directory):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _require_private(folder)
    return OwnerLayout(directory)


def _runtime_root() -> Path:
    """Return the folder that holds the owner folders of this user.

    On Windows the folder sits under the local application data folder, whose
    default permissions already keep other users out.
    """
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "agrag"
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    return base / f"agrag-{os.getuid()}"


def _require_private(folder: Path) -> None:
    """Refuse a folder that another user owns or that others can open.

    Windows folders take their access control from the user profile, so the
    check applies to POSIX folders only.
    """
    if sys.platform == "win32":
        return
    info = folder.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise OSError(f"{folder} must be a folder private to this user")


def read_discovery(layout: OwnerLayout) -> Discovery | None:
    """Return the discovery record, or None when it is missing or unreadable."""
    try:
        text = layout.discovery.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return Discovery.model_validate_json(text)
    except ValueError:
        return None


def write_discovery(layout: OwnerLayout, discovery: Discovery) -> None:
    """Publish a discovery record with an atomic rename."""
    temporary = layout.directory / f".discovery-{uuid.uuid4().hex}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(discovery.model_dump_json())
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, layout.discovery)


def remove_discovery(layout: OwnerLayout, generation: str) -> None:
    """Remove the discovery record when it still names this owner generation."""
    current = read_discovery(layout)
    if current is not None and current.generation == generation:
        layout.discovery.unlink(missing_ok=True)


@contextmanager
def file_lock(path: Path, *, blocking: bool) -> Generator[bool]:
    """Hold an exclusive lock on a file while the block runs.

    The operating system releases the lock when the process exits, even after a
    crash. Yields False instead of waiting when ``blocking`` is false and
    another process holds the lock.
    """
    with path.open("a+b") as handle:
        if not _lock_handle(handle, blocking=blocking):
            yield False
            return
        try:
            yield True
        finally:
            _unlock_handle(handle)


def _lock_handle(handle: IO[bytes], *, blocking: bool) -> bool:
    """Take the exclusive lock on an open file, or report that it is held.

    Windows locks a byte range rather than the file, and its non-blocking lock
    raises OSError instead of BlockingIOError, so the blocking form polls.
    """
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                if not blocking:
                    return False
                time.sleep(_WINDOWS_LOCK_RETRY_SECONDS)
            else:
                return True

    import fcntl  # noqa: PLC0415

    flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
    try:
        fcntl.flock(handle.fileno(), flags)
    except BlockingIOError:
        return False
    return True


def _unlock_handle(handle: IO[bytes]) -> None:
    """Release a lock taken by ``_lock_handle``."""
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl  # noqa: PLC0415

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
