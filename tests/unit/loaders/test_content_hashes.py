"""Tests that loaders set the content hash to the hash of the document text.

``Document.content_hash`` is the sha256 of ``Document.text`` for every loader
family, so a hash names the text that the chunk offsets index. For a document
read from a file, ``Document.source_hash`` is the sha256 of the raw file bytes.
Covers prose files and record files in row and table modes.
"""

import hashlib
from io import BytesIO
from pathlib import Path

import pytest

from agrag.common.data_models.document import Document
from agrag.loaders.prose import TextLoader
from agrag.loaders.records import CsvLoader, JsonlLoader, JsonLoader
from agrag.loaders.types import CsvMode, ReadOptions, SourceRef


_FIXTURES = Path(__file__).parent / "fixtures"


def _sha256(content: bytes | str) -> str:
    if isinstance(content, str):
        content = content.encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def _read(
    loader, name: str, extension: str, read_options: ReadOptions
) -> list[Document]:
    raw = (_FIXTURES / name).read_bytes()
    source = SourceRef(uri=name, extension=extension, byte_size=len(raw))
    return list(loader.load(source, BytesIO(raw), read_options))


_FILE_CASES = [
    pytest.param(TextLoader(), "sample.txt", ".txt", ReadOptions(), id="text"),
    pytest.param(
        CsvLoader(),
        "sample.csv",
        ".csv",
        ReadOptions(csv_mode=CsvMode.TABLE),
        id="csv-table",
    ),
    pytest.param(CsvLoader(), "sample.csv", ".csv", ReadOptions(), id="csv-rows"),
    pytest.param(JsonlLoader(), "sample.jsonl", ".jsonl", ReadOptions(), id="jsonl"),
    pytest.param(
        JsonLoader(), "sample_object.json", ".json", ReadOptions(), id="json-object"
    ),
]


class TestFileDocumentHashes:
    """Each file document hashes its text and its raw source bytes."""

    @pytest.mark.parametrize(
        ("loader", "name", "extension", "read_options"), _FILE_CASES
    )
    def test_hashes_cover_document_text_and_source_bytes(
        self, loader, name: str, extension: str, read_options: ReadOptions
    ) -> None:
        """Each document hashes its text and the original file bytes."""
        raw = (_FIXTURES / name).read_bytes()

        documents = _read(loader, name, extension, read_options)

        assert documents
        for document in documents:
            assert document.content_hash == _sha256(document.text)
            assert document.source_hash == _sha256(raw)
