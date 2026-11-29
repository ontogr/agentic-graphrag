"""Errors that the schema loader raises."""

from collections.abc import Sequence
from dataclasses import dataclass


class SchemaError(Exception):
    """The base class for every schema-loader error."""


@dataclass(frozen=True)
class SchemaIssue:
    """One problem found in a schema source.

    Attributes:
        path: Where the problem is, for example ``entities[2].parents``. The
            value ``schema`` means the whole schema.
        message: What is wrong and how to fix it.
    """

    path: str
    message: str


class SchemaLoadError(SchemaError, ValueError):
    """A schema source is invalid.

    The message lists every problem found, one per line, each with the path to
    the offending key.

    Attributes:
        issues: Every problem found.
        source: The file path that was read, or ``None`` for in-memory input.
    """

    def __init__(
        self, issues: Sequence[SchemaIssue], *, source: str | None = None
    ) -> None:
        """Build the message from the issues."""
        count = len(issues)
        where = f" in {source}" if source else ""
        noun = "error" if count == 1 else "errors"
        lines = [f"invalid schema{where} ({count} {noun}):"]
        lines.extend(f"  {issue.path}: {issue.message}" for issue in issues)
        super().__init__("\n".join(lines))
        self.issues = tuple(issues)
        self.source = source


class Issues:
    """Collects issues so that one load reports every problem."""

    def __init__(self) -> None:
        """Start with no issues."""
        self.items: list[SchemaIssue] = []

    def add(self, path: str, message: str) -> None:
        """Record one issue."""
        self.items.append(SchemaIssue(path, message))

    def __bool__(self) -> bool:
        """Return ``True`` when at least one issue exists."""
        return bool(self.items)

    def error(self, source: str | None = None) -> SchemaLoadError:
        """Return the error that reports every collected issue."""
        return SchemaLoadError(self.items, source=source)


class StoredSchemaError(Exception):
    """A graph's stored schema is missing or a change to it was refused."""


class StoredSchemaMissingError(StoredSchemaError):
    """The graph has no stored schema. Open it with ``Graph.open`` first."""

    def __init__(self) -> None:
        """Build the message that names the fix."""
        super().__init__(
            "The graph has no stored schema. Open it with Graph.open, or use a "
            "schema tool to set one before reading."
        )


class SchemaChangeError(StoredSchemaError):
    """A new schema removes or tightens what the stored schema allows.

    Attributes:
        changes: One line per refused change, in stored order.
    """

    def __init__(self, changes: list[str]) -> None:
        """Build the message listing every refused change."""
        super().__init__(
            "Schema change refused; pass replace_schema=True: " + "; ".join(changes)
        )
        self.changes = list(changes)


class StaleSchemaError(StoredSchemaError):
    """The stored schema changed after a writer started using an older one.

    Attributes:
        expected: The fingerprint the writer expected, or None for a first
            publication.
        current: The fingerprint found at the write boundary, or None when
            there was no stored schema.
    """

    def __init__(self, *, expected: str | None, current: str | None) -> None:
        """Build the message that tells the caller to reopen the graph."""
        super().__init__(
            "The graph's stored schema changed since this handle was opened "
            f"(expected {expected or 'none'}, found {current or 'none'}). "
            "Reopen the graph with Graph.open before writing again."
        )
        self.expected = expected
        self.current = current


class UnknownSchemaNameError(StoredSchemaError, ValueError):
    """A read named an entity label or relation type the schema does not declare.

    Attributes:
        kind: ``"entity label"`` or ``"relation type"``.
        name: The name that was passed.
        valid: The declared names, sorted.
    """

    def __init__(self, kind: str, name: str, valid: Sequence[str]) -> None:
        """Build the message listing the declared names."""
        names = ", ".join(sorted(valid)) or "(none)"
        super().__init__(f"Unknown {kind} '{name}'. Declared {kind}s: {names}.")
        self.kind = kind
        self.name = name
        self.valid = sorted(valid)
