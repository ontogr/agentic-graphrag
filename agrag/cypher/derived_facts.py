"""Cypher for reading premises and replacing derived relationships."""

from agrag.common.data_models.resolved_entity import (
    RESOLVED_AS,
    RESOLVED_ENTITY_LABEL,
)
from agrag.common.data_models.structure import DOCUMENT_ACTIVATION_LABEL, HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL, validate_identifier


def read_derived_fact_premises_query() -> str:
    """Read asserted relationships with at least one current source chunk.

    Returns the distinct endpoint ids and relationship type for each triple
    named by ``$relation_types``. The open edge check excludes sources retired
    by cutover even if their relationship evidence is awaiting cleanup.
    """
    return (
        _derived_fact_premises_match()
        + "RETURN DISTINCT source.id AS source_id, type(r) AS relation_type, "
        "target.id AS target_id"
    )


def _derived_fact_premises_match() -> str:
    """Return the shared match clauses for current asserted premises."""
    return (
        f"MATCH (source:{NODE_IDENTITY_LABEL})-[r]->(target:{NODE_IDENTITY_LABEL}) "
        "WHERE type(r) IN $premise_relation_types "
        "AND NOT coalesce(r.derived, false) "
        "AND source.merge_key IS NOT NULL AND target.merge_key IS NOT NULL "
        f"AND {pending_filter_clause('source')} "
        f"AND {pending_filter_clause('target')} AND {pending_filter_clause('r')} "
        "UNWIND r.source_chunk_ids AS chunk_id "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:Document)"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:Chunk {{id: chunk_id}}) "
        "WHERE part.invalid_at IS NULL "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} AND {pending_filter_clause('chunk')} "
    )


def read_derived_fact_groups_query() -> str:
    """Read the resolved group of each listed entity that belongs to one.

    Returns one row per entity with a committed group membership, as
    ``entity_id`` and ``group_id``. Entities without a group are absent.
    """
    return _derived_fact_groups_match() + (
        "RETURN entity.id AS entity_id, resolved.id AS group_id"
    )


def _derived_fact_groups_match() -> str:
    """Return the shared match clauses for groups of the listed entities."""
    return (
        "UNWIND $entity_ids AS entity_id "
        f"MATCH (entity:{NODE_IDENTITY_LABEL} {{id: entity_id}})"
        f"-[membership:{RESOLVED_AS}]->(resolved:{RESOLVED_ENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('entity')} "
        f"AND {pending_filter_clause('membership')} "
        f"AND {pending_filter_clause('resolved')} "
    )


def replace_derived_facts_query(relation_types: list[str]) -> str:
    """Build a guarded, atomic replacement of derived edges and counts.

    The write is skipped unless the premises and the groups of their endpoints
    still match ``$expected_premises`` and ``$expected_groups``, so a rebuild
    that read older evidence or older matches publishes nothing.
    """
    clauses = [
        "CALL { "
        f"{_derived_fact_premises_match()}"
        "RETURN collect(DISTINCT [source.id, type(r), target.id]) "
        "AS current_premises } "
        "WITH current_premises "
        "CALL { "
        f"{_derived_fact_groups_match()}"
        "RETURN collect(DISTINCT [entity.id, resolved.id]) AS current_groups } "
        "WITH current_premises, current_groups "
        "WHERE size(current_premises) = size($expected_premises) "
        "AND all(premise IN current_premises WHERE premise IN $expected_premises) "
        "AND size(current_groups) = size($expected_groups) "
        "AND all(pair IN current_groups WHERE pair IN $expected_groups) "
        f"OPTIONAL MATCH (old_source:{NODE_IDENTITY_LABEL})-[r]->"
        f"(:{NODE_IDENTITY_LABEL}) WHERE r.derived = true ",
        "WITH current_premises, current_groups, collect(r) AS old_edges ",
        "FOREACH (edge IN old_edges | DELETE edge) ",
        "WITH current_premises, current_groups ",
    ]
    for index, relation_type in enumerate(relation_types):
        relation = validate_identifier(relation_type)
        clauses.extend(
            [
                f"UNWIND $facts_{index} AS fact ",
                f"MATCH (source:{NODE_IDENTITY_LABEL} {{id: fact.source_id}}) ",
                f"MATCH (target:{NODE_IDENTITY_LABEL} {{id: fact.target_id}}) ",
                f"CREATE (source)-[:{relation} {{id: fact.id, derived: true, ",
                "rule_id: fact.rule_id, premises: fact.premises, ",
                "computed_at_activation: $activation_id}]->(target) ",
                "WITH current_premises, current_groups, count(*) AS written ",
            ]
        )
    clauses.extend(
        [
            "MATCH (activation:",
            f"{NODE_IDENTITY_LABEL}:{DOCUMENT_ACTIVATION_LABEL} ",
            "{id: $activation_id}) SET activation.derived_facts_counts = $counts "
            "RETURN true AS published",
        ]
    )
    return "".join(clauses)


def derived_facts_activation_query() -> str:
    """Find the requested activation or the latest activation for a manual run."""
    return (
        f"MATCH (activation:{NODE_IDENTITY_LABEL}:{DOCUMENT_ACTIVATION_LABEL}) "
        "RETURN activation.id AS id "
        "ORDER BY CASE WHEN activation.id = $activation_id THEN 0 ELSE 1 END, "
        "activation.activated_at DESC, activation.id DESC LIMIT 1"
    )
