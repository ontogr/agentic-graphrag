"""Exercise cycle detection on a graph deeper than Python's call stack."""

from agrag.common.data_models.derived_facts import DerivedRule, RelationPremise
from agrag.ingestion._derived_rules import derive_facts


def test_supersession_skips_only_cycle_members_in_a_deep_graph() -> None:
    """A deep cycle and self-loop leave an independent valid chain intact."""
    edges = [
        RelationPremise(
            source_id=f"node-{index:04}",
            relation_type="SUPERSEDES",
            target_id=f"node-{(index + 1) % 1200:04}",
        )
        for index in range(1200)
    ]
    edges.extend(
        RelationPremise(source_id=start, relation_type="SUPERSEDES", target_id=end)
        for start, end in [
            ("node-1199", "tail"),
            ("self", "self"),
            ("current", "prior"),
        ]
    )
    rules = [DerivedRule(id="head", kind="supersession", relation="SUPERSEDES")]

    facts, counts = derive_facts(rules, edges, {})

    assert [(fact.source_id, fact.target_id) for fact in facts] == [
        ("prior", "current"),
    ]
    assert counts[0].cycles_skipped == 1201
