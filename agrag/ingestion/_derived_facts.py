"""Rebuild derived relationships from the graph's committed source evidence."""

import json
from collections import defaultdict
from uuid import NAMESPACE_OID, uuid5

from pydantic import TypeAdapter

from agrag.common.data_models.derived_facts import (
    DerivedFactsSettings,
    DerivedRuleCount,
    RelationPremise,
)
from agrag.cypher.derived_facts import (
    clear_derived_facts_query,
    create_derived_facts_query,
    derived_facts_activation_query,
    read_derived_fact_premises_query,
    record_derived_facts_counts_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.ingestion._derived_rules import derive_facts, load_rules
from agrag.ingestion.match_blocks import acquire_match_write_lock


_COUNTS = TypeAdapter(list[DerivedRuleCount])
_PREMISES = TypeAdapter(list[RelationPremise])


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
    rules = load_rules(settings.rules_file)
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
                read_derived_fact_premises_query(), {"relation_types": relation_types}
            )
            if relation_types
            else []
        )
        facts, counts = derive_facts(rules, _PREMISES.validate_python(rows))
        batches: dict[str, list[dict[str, str]]] = defaultdict(list)
        for fact in facts:
            identity = json.dumps(
                [fact.rule_id, fact.source_id, fact.relation_type, fact.target_id]
            )
            batches[fact.relation_type].append(
                {
                    "id": str(uuid5(NAMESPACE_OID, f"DerivedFact:{identity}")),
                    "source_id": fact.source_id,
                    "target_id": fact.target_id,
                    "rule_id": fact.rule_id,
                    "premises": _PREMISES.dump_json(fact.premises).decode(),
                }
            )

        writes = [
            (create_derived_facts_query(relation_type), batch)
            for relation_type, batch in batches.items()
        ]
        await transaction.execute_write(clear_derived_facts_query())
        for query, batch in writes:
            await transaction.execute_write(
                query, {"facts": batch, "activation_id": computed_at}
            )
        await transaction.execute_write(
            record_derived_facts_counts_query(),
            {
                "activation_id": computed_at,
                "counts": _COUNTS.dump_json(counts).decode(),
            },
        )
        return counts

    return await graph_store.run_in_transaction(rebuild)
