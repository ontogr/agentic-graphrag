"""Tests for SentenceTransformerEmbedder without the ``embed-local`` extra.

The behaviour it shares with FastEmbed is covered in ``test_fastembed_dense.py``.
"""

import sys
from unittest import mock

import pytest

from agrag.embedding.errors import EmbeddingMissingExtraError
from agrag.embedding.sentence_transformers import SentenceTransformerEmbedder


class TestMissingExtra:
    """Without the extra installed, construction is fine but use raises."""

    @pytest.mark.parametrize(
        "use",
        [lambda e: e.dimensions(), lambda e: e.embed(["x"])],
        ids=["dimensions", "embed"],
    )
    async def test_use_raises_missing_extra(self, use) -> None:
        """Using the embedder without the extra raises, not ImportError."""
        embedder = SentenceTransformerEmbedder()
        with (
            mock.patch.dict(sys.modules, {"sentence_transformers": None}),
            pytest.raises(EmbeddingMissingExtraError) as exc_info,
        ):
            await use(embedder)
        assert exc_info.value.extra == "embed-local"
