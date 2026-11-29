"""Cypher fragments for document-scoped history reads."""

from typing import Any

from agrag.common.data_models.scope import DocumentScope
from agrag.cypher.entities import validate_identifier


def visible_task_clause(task_alias: str) -> str:
    """Build the predicate that keeps a task visible under the current scope.

    A task is visible when the scope selects all documents, or when every key
    it read matches an exact scope key or folder prefix. A task with no key has
    an empty list and is visible under any scope. This clause is meant for the
    ``WHERE`` of a query that binds the task under ``task_alias``.

    Args:
        task_alias: The Cypher variable bound to the task.

    Returns:
        A parenthesized Cypher predicate using ``$all_scope``, ``$scope_keys``
        and ``$scope_prefixes``.
    """
    alias = validate_identifier(task_alias)
    return (
        "($all_scope OR ("
        f"{alias}.read_document_keys IS NOT NULL "
        f"AND ALL(k IN {alias}.read_document_keys WHERE "
        "k IN $scope_keys OR any(p IN $scope_prefixes WHERE k STARTS WITH p))))"
    )


def scope_parameters(scope: DocumentScope | None) -> dict[str, Any]:
    """Return the parameters used by ``visible_task_clause``.

    Args:
        scope: The parsed scope, or None to allow every task.

    Returns:
        The scope parameters, with ``all_scope`` true for None or ``*``.
    """
    if scope is None or scope.all_documents:
        return {"all_scope": True, "scope_keys": [], "scope_prefixes": []}
    return {
        "all_scope": False,
        "scope_keys": sorted(scope.keys),
        "scope_prefixes": sorted(scope.prefixes),
    }
