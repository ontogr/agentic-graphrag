"""Document scope grammar shared by the evidence and history reads."""

from collections.abc import Iterable

from pydantic import BaseModel


class DocumentScope(BaseModel):
    """A parsed document scope.

    Attributes:
        all_documents: True when ``*`` is among the entries. It makes every
            document visible regardless of the other fields.
        keys: Exact document keys.
        prefixes: Folder prefixes. A document key matches when it starts with
            one of them.
    """

    all_documents: bool = False
    keys: frozenset[str] = frozenset()
    prefixes: frozenset[str] = frozenset()


def parse_document_scope(entries: Iterable[str]) -> DocumentScope:
    """Parse scope entries into a document scope.

    Entries are trimmed. Blank entries are ignored. ``*`` selects all documents,
    an entry ending in ``/`` is a folder prefix, and any other entry is an exact
    document key.

    Args:
        entries: Scope entries as configured by the caller.

    Returns:
        The parsed scope.

    Raises:
        ValueError: No entry remains after blanks are ignored.
    """
    keys: set[str] = set()
    prefixes: set[str] = set()
    all_documents = False
    for entry in entries:
        value = entry.strip()
        if not value:
            continue
        if value == "*":
            all_documents = True
        elif value.endswith("/"):
            prefixes.add(value)
        else:
            keys.add(value)
    if not all_documents and not keys and not prefixes:
        raise ValueError("document scope needs at least one key, prefix or *")
    return DocumentScope(
        all_documents=all_documents,
        keys=frozenset(keys),
        prefixes=frozenset(prefixes),
    )
