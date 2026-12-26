"""Constraints applied across every retrieval method in one call."""

from typing import Any

from pydantic import BaseModel, Field

from agrag.cypher.entities import filter_clause, validate_identifier


class SearchFilters(BaseModel):
    """Constraints applied across every retrieval method in one call.

    Attributes:
        labels: Entity labels a result must have, when searching
            entities.
        relation_types: Relation types a traversal can cross.
        document_ids: Restrict results to entities and chunks from these
            source documents.
        properties: Exact-match property filters, applied
            identically to Cypher WHERE clauses.
    """

    labels: list[str] = Field(default_factory=list)
    relation_types: list[str] = Field(default_factory=list)
    document_ids: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)

    def to_property_filter(self) -> dict[str, Any]:
        """Return a flat-dict filter over node properties only.

        Excludes ``labels``, which are node labels rather than
        properties on every graph backend this project supports.

        Returns:
            A dict of property name to expected value, where a list
            value means any of.
        """
        result: dict[str, Any] = {}
        if self.document_ids:
            result["document_node_id"] = self.document_ids
        for key, value in self.properties.items():
            result[key] = value
        return result

    def to_cypher_where(self, node_var: str = "node") -> tuple[str, dict[str, Any]]:
        """Return a parameterized WHERE clause fragment.

        Labels are emitted as native Cypher node labels (``node:Label``)
        rather than property filters, since Neo4j represents entity types
        as labels on nodes.  Document-id and property filters go through
        ``filter_clause`` as before.

        Args:
            node_var: The Cypher variable bound to the node.

        Returns:
            The WHERE clause text and parameters dict.

        Raises:
            ValueError: ``node_var``, any label, or any property key is not a
                valid Cypher identifier when the filter has at least one clause.
        """
        combined = self.to_property_filter()
        if not self.labels and not combined:
            return "", {}

        if combined:
            where, params = filter_clause(combined, node_var=node_var)
        else:
            validate_identifier(node_var)
            where, params = "", {}

        # Labels become native node-label checks.
        label_clauses: list[str] = []
        for label in self.labels:
            validate_identifier(label)
            label_clauses.append(f"{node_var}:{label}")

        # Merge label clauses into the WHERE fragment.
        all_clauses: list[str] = []
        if label_clauses:
            all_clauses.extend(label_clauses)
        if where:
            all_clauses.append(where[6:])  # strip "WHERE " prefix
        return "WHERE " + " AND ".join(all_clauses), params
