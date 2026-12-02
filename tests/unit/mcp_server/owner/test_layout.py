"""The owner's file lock works on Windows, where fcntl does not exist."""

import errno
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from agrag.mcp_server.owner.layout import file_lock


class _FakeLocking:
    """Stands in for msvcrt.locking and refuses a second holder of the byte range."""

    LK_NBLCK = 2
    LK_UNLCK = 0

    def __init__(self) -> None:
        """Start with the byte range free."""
        self.holder: int | None = None
        self.calls: list[int] = []

    def locking(self, descriptor: int, mode: int, length: int) -> None:
        """Lock or unlock the byte range for one file descriptor."""
        self.calls.append(mode)
        if mode == self.LK_UNLCK:
            self.holder = None
            return
        if self.holder is not None and self.holder != descriptor:
            raise OSError(errno.EACCES, "the byte range is locked")
        self.holder = descriptor


@pytest.fixture
def windows_without_fcntl(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[_FakeLocking]:
    """Simulate Windows: fcntl cannot be imported and msvcrt records its calls."""
    locking = _FakeLocking()
    fake_msvcrt = types.SimpleNamespace(
        LK_NBLCK=_FakeLocking.LK_NBLCK,
        LK_UNLCK=_FakeLocking.LK_UNLCK,
        locking=locking.locking,
    )
    monkeypatch.setitem(sys.modules, "fcntl", None)
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(sys, "platform", "win32")
    yield locking


class TestFileLock:
    """The lock is exclusive, non-blocking on request, and released after use."""

    def test_acquires_then_releases_the_lock_without_fcntl(
        self, tmp_path: Path, windows_without_fcntl: _FakeLocking
    ) -> None:
        """Hold the lock inside the block and free it when the block ends."""
        lock_file = tmp_path / "owner.lock"

        with file_lock(lock_file, blocking=False) as acquired:
            assert acquired is True
            assert windows_without_fcntl.holder is not None

        assert windows_without_fcntl.holder is None
        with file_lock(lock_file, blocking=False) as reacquired:
            assert reacquired is True

    def test_non_blocking_attempt_yields_false_while_another_holds_the_lock(
        self, tmp_path: Path, windows_without_fcntl: _FakeLocking
    ) -> None:
        """A second non-blocking attempt does not wait and reports the lock held."""
        lock_file = tmp_path / "owner.lock"

        with (
            file_lock(lock_file, blocking=False) as first,
            file_lock(lock_file, blocking=False) as second,
        ):
            assert first is True
            assert second is False
