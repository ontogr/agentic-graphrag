"""Constraints applied across every retrieval method in one call."""

from typing import Any

from pydantic import BaseModel, Field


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
