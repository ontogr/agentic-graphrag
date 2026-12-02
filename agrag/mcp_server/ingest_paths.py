"""Read text files for MCP ingestion, only from the configured roots.

The working directory and every directory in MCP_INGEST_ROOTS are roots. A
file is opened one path component at a time from its root, and every
component must be a plain name, so a symbolic link cannot lead out of a root.
"""

import os
import stat
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from agrag.mcp_server.settings import McpServerSettings


MAX_FILE_BYTES = 1_000_000
_CONFINEMENT_SUPPORTED = hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
_NOT_READABLE = "the path is not a readable file under a configured root"


def read_ingest_file(
    settings: McpServerSettings, path: str, *, cwd: Path
) -> tuple[str, str]:
    """Return the document key and UTF-8 text of a file under a configured root.

    The key is the resolved path of the file, and the scope check runs before
    the file is opened.

    Args:
        settings: Trusted roots, scope and limits.
        path: An absolute path, or a path relative to ``cwd``.
        cwd: The working directory of the session that asks for the file.

    Returns:
        The document key and the decoded text.

    Raises:
        ToolError: The platform lacks the no-follow open flags, the path is a
            glob, leaves every root, names a symbolic link or other non-file, is
            outside the document scope, or is too large.
    """
    if not _CONFINEMENT_SUPPORTED:
        raise ToolError("file ingestion needs a platform with O_NOFOLLOW")
    if any(character in path for character in "*?["):
        raise ToolError("glob patterns are not accepted; give one file path")
    if ".." in path.replace("\\", "/").split("/"):
        raise ToolError(_NOT_READABLE)
    requested = os.path.normpath(
        path if os.path.isabs(path) else os.path.join(cwd, path)
    )
    root, parts = _find_root(settings, cwd, requested)
    key = os.path.join(root, *parts)
    if not settings.allows_document(key):
        raise ToolError("the document key is outside the configured scope")
    return key, _read_beneath(root, parts)


def _find_root(
    settings: McpServerSettings, cwd: Path, requested: str
) -> tuple[str, list[str]]:
    """Return the root that holds the requested path and the components below it."""
    candidates = [os.path.realpath(cwd), *settings.roots]
    for candidate in candidates:
        root = os.path.realpath(candidate)
        prefix = root.rstrip(os.sep) + os.sep
        if requested.startswith(prefix) and len(requested) > len(prefix):
            return root, requested[len(prefix) :].split(os.sep)
    raise ToolError(_NOT_READABLE)


def _read_beneath(root: str, parts: list[str]) -> str:
    """Open a file one component at a time from its root and return its text."""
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
        data = handle.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ToolError("the file is larger than the ingestion limit")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("the file is not UTF-8 text") from None
