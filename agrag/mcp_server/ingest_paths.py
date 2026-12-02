"""Read text files for MCP ingestion, only from the configured roots.

The session's working directory and every directory in MCP_INGEST_ROOTS are
roots. A path is accepted when its real location, with symbolic links and
junctions resolved, lies under one of them. The real location is the document
key. Where the platform has the no-follow open flags, the file is also opened
one path component at a time from its root, so a link swapped in during the
read is refused.
"""

import os
import stat
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from agrag.mcp_server.settings import McpServerSettings


MAX_FILE_BYTES = 1_000_000
_NO_FOLLOW_OPEN = hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
_NOT_READABLE = "the path is not a readable file under a configured root"


def read_ingest_file(
    settings: McpServerSettings, path: str, *, cwd: Path
) -> tuple[str, str]:
    """Return the document key and UTF-8 text of a file under a configured root.

    The key is the real location of the file. The root and scope checks run
    before the file is opened.

    Args:
        settings: Trusted roots, scope and limits.
        path: An absolute path, or a path relative to ``cwd``.
        cwd: The working directory of the session that asks for the file.

    Returns:
        The document key and the decoded text.

    Raises:
        ToolError: The path is a glob, its real location is outside every root,
            it is not a regular file, it is outside the document scope, or it is
            too large or not UTF-8 text.
    """
    if any(character in path for character in "*?["):
        raise ToolError("glob patterns are not accepted; give one file path")
    requested = path if os.path.isabs(path) else os.path.join(cwd, path)
    real_path = os.path.realpath(requested)
    root = _root_containing(settings, cwd, real_path)
    if root is None:
        raise ToolError(_NOT_READABLE)
    if not settings.allows_document(real_path):
        raise ToolError("the document key is outside the configured scope")
    data = _read_bytes(root, real_path)
    if len(data) > MAX_FILE_BYTES:
        raise ToolError("the file is larger than the ingestion limit")
    try:
        return real_path, data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("the file is not UTF-8 text") from None


def _root_containing(
    settings: McpServerSettings, cwd: Path, real_path: str
) -> str | None:
    """Return the real location of the root above a real path, if there is one."""
    for candidate in (cwd, *settings.roots):
        root = os.path.realpath(candidate)
        if real_path.startswith(root.rstrip(os.sep) + os.sep):
            return root
    return None


def _read_bytes(root: str, real_path: str) -> bytes:
    """Read at most one byte past the file limit from a regular file under a root."""
    if _NO_FOLLOW_OPEN:
        relative = os.path.relpath(real_path, root)
        return _read_beneath(root, relative.split(os.sep))
    if not os.path.isfile(real_path):
        raise ToolError(_NOT_READABLE)
    try:
        with open(real_path, "rb") as handle:
            return handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise ToolError(_NOT_READABLE) from None


def _read_beneath(root: str, parts: list[str]) -> bytes:
    """Open a file one component at a time from its root and return its bytes."""
    try:
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for name in parts[:-1]:
                child = os.open(
                    name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=directory,
                )
                os.close(directory)
                directory = child
            descriptor = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
        finally:
            os.close(directory)
    except OSError:
        raise ToolError(_NOT_READABLE) from None
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ToolError(_NOT_READABLE)
        return handle.read(MAX_FILE_BYTES + 1)
