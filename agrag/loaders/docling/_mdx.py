"""Preprocess MDX content for the Markdown parser."""

from __future__ import annotations

import re


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_IMPORT_EXPORT = re.compile(r"^[ \t]*(?:import|export)[ \t]+[^\r\n]*", re.MULTILINE)
_JSX_TAG = re.compile(
    r"</?[A-Z][A-Za-z0-9_.]*\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>",
    re.DOTALL,
)


def preprocess_mdx(raw: bytes) -> bytes:
    """Remove MDX imports and JSX components while preserving source lines."""
    text = raw.decode("utf-8")
    output: list[str] = []
    outside: list[str] = []
    fence: tuple[str, int] | None = None

    def flush_outside() -> None:
        if outside:
            text = _IMPORT_EXPORT.sub("", "".join(outside))
            output.append(
                _JSX_TAG.sub(lambda match: re.sub(r"[^\r\n]", "", match.group()), text)
            )
            outside.clear()

    for line in text.splitlines(keepends=True):
        match = _FENCE.match(line)
        if fence is None:
            if match is None:
                outside.append(line)
                continue
            flush_outside()
            fence = (match.group(1)[0], len(match.group(1)))
            output.append(line)
            continue
        output.append(line)
        if match is not None:
            marker = match.group(1)
            if (
                marker[0] == fence[0]
                and len(marker) >= fence[1]
                and not line[match.end() :].strip()
            ):
                fence = None

    flush_outside()
    return "".join(output).encode("utf-8")
