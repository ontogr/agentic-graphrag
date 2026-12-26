"""Tests for decode_text in agrag.loaders.decode.

Covers BOM stripping and detection for UTF-8 and UTF-16, CRLF/CR
normalization to LF, NFKC normalization, latin-1 fallback when charset
detection returns no match, and a forced-encoding decode failure raising
DecodeError. The latin-1 fallback test monkeypatches
``agrag.loaders.decode.from_bytes`` to control the charset-detection result
without needing real ambiguous byte sequences.
"""

import pytest

from agrag.common.data_models.normalization import Normalization
from agrag.loaders.decode import decode_text
from agrag.loaders.errors import DecodeError
from agrag.loaders.types import ReadOptions


class TestDecodeText:
    """Verify BOM handling, encoding detection, and normalization."""

    @pytest.mark.parametrize("encoding", [None, "utf-8"], ids=["detected", "forced"])
    def test_strips_utf8_bom_and_reports_it(self, encoding: str | None) -> None:
        """A UTF-8 BOM is removed and reported, with or without a forced encoding."""
        decoded = decode_text(b"\xef\xbb\xbfhello", ReadOptions(encoding=encoding))
        assert decoded.text == "hello"
        assert decoded.had_bom is True
        if encoding is not None:
            assert decoded.encoding == "utf-8"

    def test_strips_utf16_bom(self) -> None:
        """A UTF-16 BOM is decoded and stripped when the encoding is forced."""
        raw = "héllo".encode("utf-16")
        decoded = decode_text(raw, ReadOptions(encoding="utf-16"))
        assert decoded.text == "héllo"
        assert decoded.had_bom is True

    def test_falls_back_to_latin1_when_detection_fails(self, monkeypatch) -> None:
        """When detection returns no match, the pipeline falls back to latin-1."""

        class _NoMatch:
            def best(self):
                return None

        monkeypatch.setattr("agrag.loaders.decode.from_bytes", lambda raw: _NoMatch())
        decoded = decode_text(b"\x80\x81\x82", ReadOptions())
        assert isinstance(decoded.text, str)
        assert decoded.encoding == "latin-1"

    def test_forced_encoding_failure_raises(self) -> None:
        """A forced encoding that cannot decode raises DecodeError."""
        with pytest.raises(DecodeError):
            decode_text(b"\xff\xfe", ReadOptions(encoding="ascii"))

    def test_computes_char_and_line_counts(self) -> None:
        """Char and line counts reflect the normalized text."""
        decoded = decode_text(b"a\nb\nc", ReadOptions())
        assert decoded.char_count == 5
        assert decoded.line_count == 3


class TestNormalizationSetting:
    """ReadOptions.normalization controls what decode_text does to the text."""

    @pytest.mark.parametrize("encoding", [None, "utf-8"], ids=["detected", "forced"])
    def test_bom_keep_leaves_the_mark_at_index_zero(self, encoding: str | None) -> None:
        """The mark stays under both detected and forced decoding."""
        read_options = ReadOptions(
            encoding=encoding, normalization=Normalization(bom="keep")
        )

        decoded = decode_text(b"\xef\xbb\xbfhello world text", read_options)

        assert decoded.text[0] == "﻿"
        assert decoded.text[1:] == "hello world text"

    def test_bom_keep_adds_nothing_to_a_file_without_a_mark(self) -> None:
        """A file with no mark does not gain one."""
        read_options = ReadOptions(normalization=Normalization(bom="keep"))

        assert decode_text(b"hello world text", read_options).text == "hello world text"

    @pytest.mark.parametrize(
        ("normalization", "expected"),
        [(Normalization(), "a\nb\nc"), (Normalization(newline="keep"), "a\r\nb\rc")],
        ids=["default", "keep"],
    )
    def test_line_endings_follow_the_setting(
        self, normalization: Normalization, expected: str
    ) -> None:
        """CRLF and lone CR become LF unless they are kept."""
        read_options = ReadOptions(normalization=normalization)

        assert decode_text(b"a\r\nb\rc", read_options).text == expected

    @pytest.mark.parametrize(
        ("form", "expected"),
        [
            (None, "fi \u00e9"),
            ("NFKC", "fi \u00e9"),
            ("NFC", "\ufb01 \u00e9"),
            ("NFD", "\ufb01 e\u0301"),
            ("NFKD", "fi e\u0301"),
            ("none", "\ufb01 e\u0301"),
        ],
        ids=["default", "NFKC", "NFC", "NFD", "NFKD", "none"],
    )
    def test_unicode_form_is_applied(self, form: str | None, expected: str) -> None:
        """Each form rewrites a ligature and an accent as its rules say."""
        source = "\ufb01 e\u0301"
        normalization = (
            Normalization() if form is None else Normalization(unicode_form=form)
        )
        read_options = ReadOptions(encoding="utf-8", normalization=normalization)

        assert decode_text(source.encode(), read_options).text == expected

    def test_content_hash_depends_on_the_setting(self) -> None:
        """The hash covers the normalized text, so settings give different hashes."""
        raw = "\ufb01".encode()

        default = decode_text(raw, ReadOptions(encoding="utf-8"))
        unnormalized = decode_text(
            raw,
            ReadOptions(
                encoding="utf-8", normalization=Normalization(unicode_form="none")
            ),
        )

        assert default.content_hash != unnormalized.content_hash

    def test_raw_settings_keep_offsets_into_the_file(self) -> None:
        """With none, keep and keep, text equals the decoded file byte for byte."""
        source = "a\r\nb ﬁ é\r\n"
        read_options = ReadOptions(
            encoding="utf-8",
            normalization=Normalization(
                bom="keep", newline="keep", unicode_form="none"
            ),
        )

        assert decode_text(source.encode(), read_options).text == source
