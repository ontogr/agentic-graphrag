"""Preprocess MDX content for the Markdown parser."""

from __future__ import annotations

import re


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_IMPORT_EXPORT = re.compile(r"^[ \t]*(?:import|export)\b.*$", re.MULTILINE)
_JSX_TAG = re.compile(
    r"</?([A-Z][A-Za-z0-9_.]*)\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>",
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
            text = "".join(outside)
            text = _IMPORT_EXPORT.sub(
                lambda match: "\n" * match.group().count("\n"),
                text,
            )
            removals: list[tuple[int, int]] = []
            opened: list[tuple[str, int, int]] = []
            for match in _JSX_TAG.finditer(text):
                tag = match.group(1)
                token = match.group()
                if token.startswith("</"):
                    if opened and opened[-1][0] == tag:
                        _, start, end = opened.pop()
                        removals.extend(((start, end), (match.start(), match.end())))
                elif token.rstrip().endswith("/>"):
                    removals.append((match.start(), match.end()))
                else:
                    opened.append((tag, match.start(), match.end()))

            for start, end in sorted(removals, reverse=True):
                preserved = "\n" * text[start:end].count("\n")
                text = text[:start] + preserved + text[end:]
            output.append(text)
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
            if marker[0] == fence[0] and len(marker) >= fence[1]:
                fence = None

    flush_outside()
    return "".join(output).encode("utf-8")
