"""Load and evaluate deterministic derived relationship rules."""

from collections import defaultdict, deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from agrag.common.data_models.derived_facts import (
    DerivedFact,
    DerivedRule,
    DerivedRuleCount,
    RelationPremise,
)
from agrag.common.data_models.resolved_entity import RESOLVED_AS
from agrag.cypher.entities import validate_identifier


def load_rules(path: Path) -> list[DerivedRule]:
    """Load and validate derived fact rules from a YAML file."""
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid derived facts YAML in {path}: {exc}") from exc
    if isinstance(data, dict):
        data = data.get("rules")
    if not isinstance(data, list):
        raise ValueError("derived facts file must contain a rules list")

    rules: list[DerivedRule] = []
    seen: set[str] = set()
    for raw_rule in data:
        try:
            rule = DerivedRule.model_validate(raw_rule)
        except ValidationError as exc:
            raise ValueError(f"invalid derived facts rule: {exc}") from exc
        validate_identifier(rule.relation)
        if rule.id in seen:
            raise ValueError(f"duplicate derived facts rule id: {rule.id}")
        seen.add(rule.id)
        if rule.kind == "transitive" and rule.max_hops is None:
            raise ValueError(f"transitive rule {rule.id!r} requires max_hops")
        if rule.kind == "supersession" and rule.max_hops is not None:
            raise ValueError(f"supersession rule {rule.id!r} cannot set max_hops")
        rules.append(rule)
    return rules


def derive_facts(
    rules: list[DerivedRule],
    edges: list[RelationPremise],
    groups: Mapping[str, str],
) -> tuple[list[DerivedFact], list[DerivedRuleCount]]:
    """Evaluate rules on matched groups and return facts with proof paths.

    ``groups`` maps an entity id to its resolved group id. An entity absent
    from it is its own group. A derived fact joins one fixed member of each
    group, and its proof adds a ``RESOLVED_AS`` step wherever two chain steps
    meet on different members of one group.
    """
    facts: list[DerivedFact] = []
    counts: list[DerivedRuleCount] = []
    unique_edges = sorted(set(edges), key=_edge_key)

    for rule in rules:
        matching = [
            edge for edge in unique_edges if edge.relation_type == rule.relation
        ]
        if rule.kind == "transitive":
            added = _derive_transitive(rule, matching, groups)
            cycles: set[str] = set()
        else:
            added, cycles = _derive_supersession(rule, matching, groups)

        facts.extend(added[key] for key in sorted(added))
        counts.append(
            DerivedRuleCount(
                rule_id=rule.id,
                edges_added=len(added),
                cycles_skipped=len(cycles),
            )
        )
    return facts, counts


def _group_of(groups: Mapping[str, str], entity_id: str) -> str:
    return groups.get(entity_id, entity_id)


def _with_joins(steps: list[RelationPremise]) -> list[RelationPremise]:
    """Insert a join step wherever consecutive steps meet on different members."""
    proof: list[RelationPremise] = []
    previous: RelationPremise | None = None
    for step in steps:
        if previous is not None and previous.target_id != step.source_id:
            proof.append(
                RelationPremise(
                    source_id=previous.target_id,
                    relation_type=RESOLVED_AS,
                    target_id=step.source_id,
                )
            )
        proof.append(step)
        previous = step
    return proof


def _derive_transitive(
    rule: DerivedRule, edges: list[RelationPremise], groups: Mapping[str, str]
) -> dict[tuple[str, str, str], DerivedFact]:
    adjacency: dict[str, list[RelationPremise]] = defaultdict(list)
    direct: set[tuple[str, str]] = set()
    for edge in edges:
        source_group = _group_of(groups, edge.source_id)
        target_group = _group_of(groups, edge.target_id)
        if source_group == target_group:
            continue
        direct.add((source_group, target_group))
        adjacency[source_group].append(edge)
    for outgoing in adjacency.values():
        outgoing.sort(key=lambda edge: edge.target_id)

    added: dict[tuple[str, str, str], DerivedFact] = {}
    for start in sorted(adjacency):
        queue = deque([(start, [])])
        visited = {start}
        while queue:
            current, proof = queue.popleft()
            if len(proof) >= (rule.max_hops or 0):
                continue
            for edge in adjacency.get(current, []):
                target = _group_of(groups, edge.target_id)
                if target in visited:
                    continue
                visited.add(target)
                next_proof = [*proof, edge]
                if len(next_proof) >= 2 and (start, target) not in direct:
                    key = (start, target, rule.relation)
                    added[key] = DerivedFact(
                        source_id=next_proof[0].source_id,
                        target_id=edge.target_id,
                        relation_type=rule.relation,
                        rule_id=rule.id,
                        premises=_with_joins(next_proof),
                    )
                queue.append((target, next_proof))
    return added


def _derive_supersession(
    rule: DerivedRule, edges: list[RelationPremise], groups: Mapping[str, str]
) -> tuple[dict[tuple[str, str, str], DerivedFact], set[str]]:
    chain_edges: list[RelationPremise] = []
    intra_group_edges: list[RelationPremise] = []
    for edge in edges:
        if _group_of(groups, edge.source_id) == _group_of(groups, edge.target_id):
            intra_group_edges.append(edge)
        else:
            chain_edges.append(edge)

    group_edges = [
        RelationPremise(
            source_id=_group_of(groups, edge.source_id),
            relation_type=edge.relation_type,
            target_id=_group_of(groups, edge.target_id),
        )
        for edge in chain_edges
    ]
    cycles = _cycle_members(group_edges)
    cycles.update(
        _group_of(groups, member) for member in _cycle_members(intra_group_edges)
    )

    incoming: dict[str, list[RelationPremise]] = defaultdict(list)
    for edge in chain_edges:
        incoming[_group_of(groups, edge.target_id)].append(edge)
    for parents in incoming.values():
        parents.sort(key=lambda edge: edge.source_id)

    added: dict[tuple[str, str, str], DerivedFact] = {}
    entities = {_group_of(groups, edge.target_id) for edge in chain_edges}
    entities.update(_group_of(groups, edge.source_id) for edge in chain_edges)
    for start in sorted(entities - cycles):
        queue = deque([(start, [])])
        visited = {start}
        while queue:
            current, reverse_proof = queue.popleft()
            parents = incoming.get(current, [])
            if not parents and reverse_proof:
                key = (start, current, "SUPERSEDED_BY")
                added[key] = DerivedFact(
                    source_id=reverse_proof[0].target_id,
                    target_id=reverse_proof[-1].source_id,
                    relation_type="SUPERSEDED_BY",
                    rule_id=rule.id,
                    premises=_with_joins(list(reversed(reverse_proof))),
                )
            for edge in parents:
                parent = _group_of(groups, edge.source_id)
                if parent in cycles or parent in visited:
                    continue
                visited.add(parent)
                queue.append((parent, [*reverse_proof, edge]))
    return added, cycles


def _cycle_members(edges: list[RelationPremise]) -> set[str]:  # noqa: PLR0912, PLR0915
    """Return entities that belong to a directed cycle."""
    adjacency: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        adjacency[edge.source_id].append(edge.target_id)
    for targets in adjacency.values():
        targets.sort()

    index = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    component_stack: list[str] = []
    on_stack: set[str] = set()
    cycles: set[str] = set()

    entities = set(adjacency)
    entities.update(target for targets in adjacency.values() for target in targets)
    for root in sorted(entities):
        if root in indices:
            continue

        indices[root] = index
        lowlinks[root] = index
        index += 1
        component_stack.append(root)
        on_stack.add(root)
        traversal_stack = [(root, 0)]

        while traversal_stack:
            entity, next_target_index = traversal_stack[-1]
            targets = adjacency.get(entity, [])
            if next_target_index < len(targets):
                target = targets[next_target_index]
                traversal_stack[-1] = (entity, next_target_index + 1)
                if target not in indices:
                    indices[target] = index
                    lowlinks[target] = index
                    index += 1
                    component_stack.append(target)
                    on_stack.add(target)
                    traversal_stack.append((target, 0))
                elif target in on_stack:
                    lowlinks[entity] = min(lowlinks[entity], indices[target])
                continue

            traversal_stack.pop()
            if traversal_stack:
                parent = traversal_stack[-1][0]
                lowlinks[parent] = min(lowlinks[parent], lowlinks[entity])

            if lowlinks[entity] != indices[entity]:
                continue
            component: list[str] = []
            while True:
                member = component_stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == entity:
                    break
            if len(component) > 1 or entity in adjacency.get(entity, []):
                cycles.update(component)
    return cycles


def _edge_key(edge: RelationPremise) -> tuple[str, str, str]:
    return edge.source_id, edge.relation_type, edge.target_id
