"""Rebuild derived relationships from the graph's committed source evidence."""

import json
from uuid import NAMESPACE_OID, uuid5

from pydantic import TypeAdapter

from agrag.common.data_models.derived_facts import (
    DerivedFactsSettings,
    DerivedRule,
    DerivedRuleCount,
    RelationPremise,
)
from agrag.cypher.derived_facts import (
    derived_facts_activation_query,
    read_derived_fact_groups_query,
    read_derived_fact_premises_query,
    replace_derived_facts_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreWriteConflictError
from agrag.ingestion._derived_rules import derive_facts, load_rules
from agrag.ingestion.match_blocks import acquire_match_write_lock
from agrag.schema.stored import read_stored_schema


_COUNTS = TypeAdapter(list[DerivedRuleCount])
_PREMISES = TypeAdapter(list[RelationPremise])


async def validate_derived_facts_settings(
    graph_store: GraphStore, settings: DerivedFactsSettings
) -> list[DerivedRule]:
    """Validate configured rule relation types against the stored schema."""
    if settings.rules_file is None:
        return []
    rules = load_rules(settings.rules_file)
    schema = await read_stored_schema(graph_store)
    if schema is None:
        raise ValueError("derived facts require a stored graph schema")
    relation_types = {relation.label for relation in schema.relations}
    unknown = sorted({rule.relation for rule in rules} - relation_types)
    if unknown:
        raise ValueError(
            "derived facts rules reference relation types missing from the active "
            f"schema: {', '.join(unknown)}"
        )
    return rules


async def recompute_derived_facts(
    graph_store: GraphStore,
    settings: DerivedFactsSettings,
    *,
    activation_id: str | None = None,
) -> list[DerivedRuleCount]:
    """Replace derived relationships and record the counts on an activation.

    Args:
        graph_store: The graph whose current source relations supply premises.
        settings: The rules file for this graph. Without a path, no work runs.
        activation_id: The triggering activation. None uses the latest activation.

    Returns:
        The number of edges added and cycle members skipped for each rule.
    """
    if settings.rules_file is None:
        return []
    rules = await validate_derived_facts_settings(graph_store, settings)
    relation_types = sorted({rule.relation for rule in rules})

    async def rebuild(transaction: GraphStoreTransaction) -> list[DerivedRuleCount]:
        """Read the premises while holding the same lock as cutover."""
        await acquire_match_write_lock(transaction)
        activations = await transaction.execute_read(
            derived_facts_activation_query(), {"activation_id": activation_id}
        )
        if not activations:
            return []
        computed_at = str(activations[0]["id"])
        rows = (
            await transaction.execute_read(
                read_derived_fact_premises_query(),
                {"premise_relation_types": relation_types},
            )
            if relation_types
            else []
        )
        premises = _PREMISES.validate_python(rows)
        entity_ids = sorted(
            {
                entity_id
                for premise in premises
                for entity_id in (premise.source_id, premise.target_id)
            }
        )
        group_rows = await transaction.execute_read(
            read_derived_fact_groups_query(), {"entity_ids": entity_ids}
        )
        # An entity can have two groups until a cutover's cleanup drops the old
        # one, so the publish check compares every membership.
        memberships = sorted(
            {(str(row["entity_id"]), str(row["group_id"])) for row in group_rows}
        )
        groups = dict(memberships)
        facts, counts = derive_facts(rules, premises, groups)
        batches: dict[str, list[dict[str, str]]] = {}
        for fact in facts:
            identity = json.dumps(
                [fact.rule_id, fact.source_id, fact.relation_type, fact.target_id]
            )
            batches.setdefault(fact.relation_type, []).append(
                {
                    "id": str(uuid5(NAMESPACE_OID, f"DerivedFact:{identity}")),
                    "source_id": fact.source_id,
                    "target_id": fact.target_id,
                    "rule_id": fact.rule_id,
                    "premises": _PREMISES.dump_json(fact.premises).decode(),
                }
            )

        published = await transaction.execute_write(
            replace_derived_facts_query(sorted(batches)),
            {
                **{
                    f"facts_{index}": batches[relation_type]
                    for index, relation_type in enumerate(sorted(batches))
                },
                "premise_relation_types": relation_types,
                "entity_ids": entity_ids,
                "expected_groups": [list(pair) for pair in memberships],
                "expected_premises": [
                    list(triple)
                    for triple in sorted(
                        {
                            (row.source_id, row.relation_type, row.target_id)
                            for row in premises
                        }
                    )
                ],
                "activation_id": computed_at,
                "counts": _COUNTS.dump_json(counts).decode(),
            },
        )
        if not published:
            raise GraphStoreWriteConflictError(
                "Source evidence changed while derived facts were being rebuilt."
            )
        return counts

    return await graph_store.run_in_transaction(rebuild)
