"""Read YAML front matter from Markdown sources."""

from __future__ import annotations

import yaml


def split_front_matter(raw: bytes) -> tuple[bytes, dict[object, object]]:
    """Remove a valid YAML front matter block from Markdown bytes."""
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0] not in (b"---\n", b"---\r\n", b"---"):
        return raw, {}

    closing_index = next(
        (
            index
            for index, line in enumerate(lines[1:], start=1)
            if line in (b"---\n", b"---\r\n", b"---", b"...\n", b"...\r\n", b"...")
        ),
        None,
    )
    if closing_index is None:
        return raw, {}

    try:
        metadata = yaml.safe_load(b"".join(lines[1:closing_index]))
    except (yaml.YAMLError, ValueError):
        return raw, {}
    if not isinstance(metadata, dict):
        return raw, {}

    return b"".join(lines[closing_index + 1 :]), metadata
