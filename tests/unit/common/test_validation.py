"""Tests for the shared guard functions in agrag.common.validation.

Covers require_encrypted_remote_connection's default posture (a remote
plaintext connection is allowed unless it carries a credential, since a
schemeless or unparsable URL is deliberately not flagged) versus its
stricter ``require_encryption=True`` mode (rejects any remote plaintext
connection, credential or not, while still allowing loopback hosts), and
require_positive_batch_size enforcing its numeric contract.
"""

from contextlib import nullcontext

import pytest

from agrag.common.validation import (
    require_encrypted_remote_connection,
    require_positive_batch_size,
)


class TestRequireEncryptedRemoteConnection:
    """require_encrypted_remote_connection guards against leaking credentials."""

    @pytest.mark.parametrize(
        ("url", "has_credential", "require_encryption", "rejected"),
        [
            pytest.param("http://localhost:6333", True, False, False, id="loopback"),
            pytest.param(
                "http://example.com:6333", False, False, False, id="no-credential"
            ),
            pytest.param(
                "https://example.com:6333", True, False, False, id="encrypted"
            ),
            pytest.param("example.remote.network", True, False, False, id="schemeless"),
            pytest.param(
                "http://example.com:6333", True, False, True, id="plaintext-credential"
            ),
            pytest.param(
                "http://localhost:6333", False, True, False, id="strict-loopback"
            ),
            pytest.param(
                "https://example.com:6333", False, True, False, id="strict-encrypted"
            ),
            pytest.param(
                "http://example.com:6333", False, True, True, id="strict-plaintext"
            ),
        ],
    )
    def test_rejects_only_unsafe_remote_connections(
        self,
        url: str,
        has_credential: bool,
        require_encryption: bool,
        rejected: bool,
    ) -> None:
        """Remote plaintext is refused with a credential, or always in strict mode."""
        expected = (
            pytest.raises(ValueError, match="unencrypted")
            if rejected
            else nullcontext()
        )

        with expected:
            require_encrypted_remote_connection(
                url=url,
                has_credential=has_credential,
                encrypted_schemes={"https"},
                require_encryption=require_encryption,
            )


class TestRequirePositiveBatchSize:
    """require_positive_batch_size guards every backend's batching contract."""

    @pytest.mark.parametrize(
        ("batch_size", "rejected"),
        [(1, False), (10_000, False), (0, True), (-1, True)],
    )
    def test_rejects_non_positive_values(self, batch_size: int, rejected: bool) -> None:
        """Zero breaks range() and a negative value would skip every record."""
        expected = pytest.raises(ValueError) if rejected else nullcontext()

        with expected:
            require_positive_batch_size(batch_size)
