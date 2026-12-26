"""Tests for the shared guard functions in agrag.common.validation.

Covers require_encrypted_remote_connection's default posture (a remote
plaintext connection is allowed unless it carries a credential, since a
schemeless or unparsable URL is deliberately not flagged) versus its
stricter ``require_encryption=True`` mode (rejects any remote plaintext
connection, credential or not, while still allowing loopback hosts), and
and require_positive_batch_size enforcing its numeric contract, parametrized
over valid and invalid values.
"""

import pytest

from agrag.common.validation import (
    require_encrypted_remote_connection,
    require_positive_batch_size,
)


class TestRequireEncryptedRemoteConnection:
    """require_encrypted_remote_connection guards against leaking credentials."""

    @pytest.mark.parametrize(
        ("url", "has_credential"),
        [
            pytest.param("http://localhost:6333", True, id="loopback"),
            pytest.param("http://example.com:6333", False, id="no-credential"),
            pytest.param("https://example.com:6333", True, id="encrypted"),
            pytest.param("example.remote.network", True, id="schemeless"),
        ],
    )
    def test_allows_connections_without_known_remote_plaintext_credentials(
        self, url: str, has_credential: bool
    ) -> None:
        """The default policy rejects only known remote plaintext credential use."""
        require_encrypted_remote_connection(
            url=url,
            has_credential=has_credential,
            encrypted_schemes={"https"},
        )

    def test_remote_plaintext_with_credential_raises(self) -> None:
        """A remote host, plaintext scheme, and a credential together raise."""
        with pytest.raises(ValueError, match="unencrypted"):
            require_encrypted_remote_connection(
                url="http://example.com:6333",
                has_credential=True,
                encrypted_schemes={"https"},
            )

    @pytest.mark.parametrize(
        "url", ["http://localhost:6333", "https://example.com:6333"]
    )
    def test_strict_mode_allows_loopback_and_encrypted_connections(
        self, url: str
    ) -> None:
        """Strict mode permits loopback and encrypted remote connections."""
        require_encrypted_remote_connection(
            url=url,
            has_credential=False,
            encrypted_schemes={"https"},
            require_encryption=True,
        )

    def test_require_encryption_rejects_remote_plaintext_without_credential(
        self,
    ) -> None:
        """require_encryption rejects plaintext to a remote host even without one.

        This is the opt-in stricter posture: a deployment that wants every
        non-local connection encrypted, not just ones carrying a credential.
        """
        with pytest.raises(ValueError, match="unencrypted"):
            require_encrypted_remote_connection(
                url="http://example.com:6333",
                has_credential=False,
                encrypted_schemes={"https"},
                require_encryption=True,
            )


class TestRequirePositiveBatchSize:
    """require_positive_batch_size guards every backend's batching contract."""

    @pytest.mark.parametrize("batch_size", [1, 256, 10_000])
    def test_accepts_positive_values(self, batch_size: int) -> None:
        """A positive batch size passes without error."""
        require_positive_batch_size(batch_size)

    @pytest.mark.parametrize("batch_size", [0, -1], ids=["zero", "negative"])
    def test_rejects_non_positive_values(self, batch_size: int) -> None:
        """Zero breaks range() and a negative value would skip every record."""
        with pytest.raises(ValueError):
            require_positive_batch_size(batch_size)
