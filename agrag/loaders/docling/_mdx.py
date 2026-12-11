"""Preprocess MDX content for the Markdown parser."""

from __future__ import annotations

import re


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INDENTED_CODE = re.compile(r"(?: {4}|\t)\S")
_IMPORT_EXPORT = re.compile(r"^[ \t]*(?:import|export)[ \t]+[^\r\n]*", re.MULTILINE)
_CODE_SPAN_OR_JSX_TAG = re.compile(
    r"(`+).+?\1"
    r"|</?[A-Z][A-Za-z0-9_.]*\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>",
    re.DOTALL,
)


def _blank_jsx_tag(match: re.Match[str]) -> str:
    """Return a code span unchanged, or a JSX tag with its line breaks kept."""
    if match.group(1) is not None:
        return match.group(0)
    return re.sub(r"[^\r\n]", "", match.group(0))


def preprocess_mdx(raw: bytes) -> bytes:
    """Remove MDX imports and JSX components while preserving source lines.

    Fenced code, indented code blocks, and inline code spans keep their text.
    """
    text = raw.decode("utf-8")
    output: list[str] = []
    outside: list[str] = []
    fence: tuple[str, int] | None = None
    previous = ""
    previous_is_code = False

    def flush_outside() -> None:
        if outside:
            text = _IMPORT_EXPORT.sub("", "".join(outside))
            output.append(_CODE_SPAN_OR_JSX_TAG.sub(_blank_jsx_tag, text))
            outside.clear()

    for line in text.splitlines(keepends=True):
        match = _FENCE.match(line)
        is_code = False
        if fence is None:
            is_code = (
                match is None
                and _INDENTED_CODE.match(line) is not None
                and (not previous.strip() or previous_is_code)
            )
            if match is None and not is_code:
                outside.append(line)
            else:
                flush_outside()
                output.append(line)
                if match is not None:
                    fence = (match.group(1)[0], len(match.group(1)))
        else:
            output.append(line)
            if match is not None:
                marker = match.group(1)
                if (
                    marker[0] == fence[0]
                    and len(marker) >= fence[1]
                    and not line[match.end() :].strip()
                ):
                    fence = None
        previous, previous_is_code = line, is_code

    flush_outside()
    return "".join(output).encode("utf-8")
