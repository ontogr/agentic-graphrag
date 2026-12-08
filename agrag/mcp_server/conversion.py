"""Convert files for MCP ingestion within time and size limits.

The size of a file does not bound the work that Docling does on it. Each conversion
runs in a worker process, which is killed when it takes too long or its job is
cancelled. The worker is reused, so Docling is imported once.
"""

import io
import os
from zipfile import BadZipFile, ZipFile

import anyio
from anyio import BrokenWorkerProcess, to_process
from mcp.server.mcpserver.exceptions import ToolError

from agrag.common.data_models.document import Document
from agrag.loaders import registry
from agrag.loaders.errors import DocumentConversionError
from agrag.loaders.types import ReadOptions, SourceRef


CONVERSION_TIMEOUT_SECONDS = 180
MAX_UNPACKED_BYTES = 50_000_000


def check_unpacked_size(data: bytes) -> None:
    """Refuse a zip-based office file whose contents unpack past the limit.

    Bytes that are not a zip archive pass, so that the converter reports them.

    Raises:
        ToolError: The members declare more than ``MAX_UNPACKED_BYTES``.
    """
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(member.file_size for member in archive.infolist())
    except BadZipFile:
        return
    if unpacked > MAX_UNPACKED_BYTES:
        raise ToolError("the file unpacks to more than the conversion limit")


async def convert_document(source: SourceRef, data: bytes) -> Document:
    """Return the Document that the registered loader reads from ``data``.

    Raises:
        DocumentConversionError: The loader failed, the conversion passed
            ``CONVERSION_TIMEOUT_SECONDS``, or the worker process stopped.
    """
    try:
        with anyio.fail_after(CONVERSION_TIMEOUT_SECONDS):
            return await to_process.run_sync(_convert, source, data, cancellable=True)
    except TimeoutError:
        raise DocumentConversionError(
            f"conversion took longer than {CONVERSION_TIMEOUT_SECONDS} seconds"
        ) from None
    except BrokenWorkerProcess:
        raise DocumentConversionError(
            "the conversion process stopped, possibly because it ran out of memory"
        ) from None


def _convert(source: SourceRef, data: bytes) -> Document:
    """Run the loader inside the worker process."""
    # anyio never reads the worker's stderr pipe, so native library output would
    # fill it and block the worker.
    with open(os.devnull, "w") as devnull:
        os.dup2(devnull.fileno(), 2)
    try:
        loader = registry.for_source(source)
        return next(loader.load(source, io.BytesIO(data), ReadOptions()))
    except Exception as error:
        # Not every loader error can be pickled back to the server.
        raise DocumentConversionError(str(error)) from None
