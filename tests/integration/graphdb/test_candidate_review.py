"""Exercise candidate review against the configured Neo4j service."""

import importlib.util
import json
from collections.abc import Sequence
from uuid import UUID, uuid4

import pytest

from agrag.candidates import (
    CandidateQuery,
    approve_candidates,
    list_candidates,
    prune_candidates,
    reject_candidates,
    relabel_candidates,
)
from agrag.candidates.errors import PatchNotAppliedError
from agrag.candidates.patch import candidate_patch, read_patch
from agrag.common.data_models.candidate import CandidateRecord
from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.embedding.base import Embedder
from agrag.ingestion import Extractor, Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.schema import load_schema
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store


neo4j_missing = importlib.util.find_spec("neo4j") is None

pytestmark = pytest.mark.xdist_group(name="candidate_rows")


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestCandidateReview:
    """Review transitions preserve candidate state and create a patch."""

    async def test_covered_relation_keeps_candidate_id_with_typed_endpoint(
        self,
    ) -> None:
        """A covered relation is retained when a known label resolves ambiguity."""
        store = build_test_store()
        await store.connect()
        ids = {name: uuid4() for name in ("chunk", "ada", "person", "org", "edge")}
        record = CandidateRecord(
            id=ids["edge"],
            kind="relation",
            label="WORKS_FOR",
            source_text="Ada",
            target_text="Beacon",
            target_label="Organization",
            confidence=0.8,
            reason="unresolved_endpoint",
            chunk_id=ids["chunk"],
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(p:_Node:Person {id: $person, name: 'Beacon', "
                "merge_key: 'Person:beacon'}), "
                "(o:_Node:Organization {id: $org, name: 'Beacon', "
                "merge_key: 'Organization:beacon'}), "
                "(a:_MergeAlias {merge_key: 'Person:ada', entity_id: $ada}), "
                "(p_alias:_MergeAlias {merge_key: 'Person:beacon', "
                "entity_id: $person}), "
                "(o_alias:_MergeAlias {merge_key: 'Organization:beacon', "
                "entity_id: $org})",
                {name: str(value) for name, value in ids.items()},
            )
            await store.execute_write(
                "CREATE (a:_Node:Person {id: $id, name: 'Ada', "
                "merge_key: 'Person:ada'})",
                {"id": str(ids["ada"])},
            )
            await store.upsert_candidates([record])

            listed = await list_candidates(
                store,
                CandidateQuery(label="WORKS_FOR"),
                schema=DEFAULT_SCHEMA,
            )
            assert len(listed) == 1
            assert listed[0].candidate.source_label is None

            approval = await approve_candidates(
                store, DEFAULT_SCHEMA, candidate_ids=[record.id]
            )

            assert approval.outcome.changed == [record.key]
            assert approval.patch is not None
            assert approval.patch.candidate_ids == [record.id]
            assert approval.patch.additions["relations"] == []
        finally:
            await store.execute_write(
                "MATCH (n) WHERE n.id IN $ids DETACH DELETE n",
                {"ids": [str(value) for value in ids.values()]},
            )
            await store.execute_write(
                "MATCH (a:_MergeAlias) WHERE a.entity_id IN $ids DELETE a",
                {"ids": [str(ids[name]) for name in ("ada", "person", "org")]},
            )
            await store.close()

    async def test_lists_approves_and_rejects_candidates(self) -> None:
        """Approval returns schema additions and rejection remains in the store."""
        store = build_test_store()
        await store.connect()
        chunk_id = str(uuid4())
        approve_record = CandidateRecord(
            kind="entity",
            label="ReviewNovelEntity",
            text="Review sample",
            confidence=0.7,
            reason="entity_band",
            chunk_id=uuid4(),
        )
        reject_record = CandidateRecord(
            kind="entity",
            label="ReviewRejectedEntity",
            text="Reject sample",
            confidence=0.6,
            reason="entity_band",
            chunk_id=uuid4(),
        )
        covered_record = CandidateRecord(
            kind="entity",
            label="Person",
            text="Covered sample",
            confidence=0.9,
            reason="entity_band",
            chunk_id=uuid4(),
            sighting_count=3,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $id}})",
                {"id": chunk_id},
            )
            approved_candidate = approve_record.model_copy(
                update={"chunk_id": UUID(chunk_id)}
            )
            rejected_candidate = reject_record.model_copy(
                update={"chunk_id": UUID(chunk_id)}
            )
            covered_candidate = covered_record.model_copy(
                update={"chunk_id": UUID(chunk_id)}
            )
            await store.upsert_candidates(
                [approved_candidate, rejected_candidate, covered_candidate]
            )

            groups = await list_candidates(
                store, CandidateQuery(label="ReviewNovelEntity")
            )
            assert len(groups) == 1
            assert groups[0].sighting_count == 1
            visible_page = await list_candidates(
                store,
                CandidateQuery(kind="entity", label="ReviewNovelEntity"),
                schema=DEFAULT_SCHEMA,
                limit=1,
            )
            assert len(visible_page) == 1
            assert visible_page[0].candidate.label == "ReviewNovelEntity"
            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[approved_candidate.id],
                type_descriptions={"entity": {"ReviewNovelEntity": "A review sample."}},
            )
            rejection = await reject_candidates(store, keys=[rejected_candidate.key])

            assert approval.outcome.changed == [approved_candidate.key]
            assert approval.patch is not None
            assert approval.patch.additions["entities"] == [
                {"label": "ReviewNovelEntity", "description": "A review sample."}
            ]
            assert rejection.changed == [rejected_candidate.key]
            states = await store.execute_read(
                "MATCH (c:Candidate) WHERE c.id IN $ids "
                "RETURN c.id AS id, c.state AS state",
                {"ids": [str(approved_candidate.id), str(rejected_candidate.id)]},
            )
            assert {row["id"]: row["state"] for row in states} == {
                str(approved_candidate.id): "approved",
                str(rejected_candidate.id): "rejected",
            }
        finally:
            await store.execute_write(
                "MATCH (n) WHERE n.id IN $ids DETACH DELETE n",
                {
                    "ids": [
                        chunk_id,
                        str(approve_record.id),
                        str(reject_record.id),
                        str(covered_record.id),
                    ]
                },
            )
            await store.close()

    async def test_approval_writes_repeatable_patch_artifact(self, tmp_path) -> None:
        """Entity approval emits a patch file that can be read back exactly."""
        store = build_test_store()
        await store.connect()
        chunk_ids = [str(uuid4()), str(uuid4())]
        records = [
            CandidateRecord(
                kind="entity",
                label="ReviewArtifactEntity",
                text=text,
                confidence=0.8,
                reason="entity_band",
                chunk_id=UUID(chunk_id),
            )
            for text, chunk_id in zip(
                ("Artifact sample", "The Artifact sample"), chunk_ids, strict=True
            )
        ]
        path = tmp_path / "candidate-patch.json"
        try:
            await store.execute_write(
                f"UNWIND $ids AS id CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
                "{id: id})",
                {"ids": chunk_ids},
            )
            await store.upsert_candidates(records)
            result = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[records[0].id],
                output=path,
                type_descriptions={
                    "entity": {"ReviewArtifactEntity": "A sample from a test."}
                },
            )

            assert result.patch is not None
            assert path.exists()
            assert read_patch(path) == result.patch
            assert json.loads(path.read_text())["candidate_ids"] == sorted(
                str(record.id) for record in records
            )
            assert result.patch.evidence["entity:ReviewArtifactEntity"] == 2
        finally:
            await store.execute_write(
                "MATCH (n) WHERE n.id IN $ids DETACH DELETE n",
                {"ids": chunk_ids + [str(candidate.id) for candidate in records]},
            )
            await store.close()

    async def test_candidate_review_patch_conversion_and_pruning(  # noqa: PLR0915
        self, tmp_path
    ):
        """Review, schema activation, conversion and pruning work end to end."""
        store = build_test_store()
        await store.connect()
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_ReviewEmbedder(),
            extractor=_ReviewExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        ids = {
            name: uuid4()
            for name in (
                "ada",
                "beacon",
                "ambiguous",
                "ambiguous_org",
                "chunk_relation",
                "chunk_property",
                "chunk_rejected",
                "chunk_prunable",
                "relation",
                "property",
                "ambiguous_relation",
                "rejected",
                "prunable",
            )
        }
        patch_path = tmp_path / "review-patch.json"
        report_path = tmp_path / "conversion-report.json"
        records = [
            CandidateRecord(
                id=ids["relation"],
                kind="relation",
                label="MENTORS",
                source_text="Ada",
                target_text="Beacon Inc",
                confidence=0.8,
                reason="unresolved_endpoint",
                chunk_id=ids["chunk_relation"],
            ),
            CandidateRecord(
                id=ids["property"],
                kind="property",
                label="review_score",
                text="42",
                source_text="Ada",
                source_label="Person",
                confidence=0.7,
                reason="property",
                chunk_id=ids["chunk_property"],
            ),
            CandidateRecord(
                id=ids["ambiguous_relation"],
                kind="relation",
                label="MENTORS",
                source_text="Ada",
                target_text="Beacon",
                confidence=0.6,
                reason="unresolved_endpoint",
                chunk_id=ids["chunk_property"],
            ),
            CandidateRecord(
                id=ids["rejected"],
                kind="entity",
                label="ReviewRejected",
                text="Do not restore",
                confidence=0.4,
                reason="entity_band",
                chunk_id=ids["chunk_rejected"],
            ),
            CandidateRecord(
                id=ids["prunable"],
                kind="entity",
                label="ReviewDiscarded",
                text="Discard me",
                confidence=0.3,
                reason="entity_band",
                chunk_id=ids["chunk_prunable"],
            ),
        ]
        try:
            await store.execute_write(
                f"UNWIND $rows AS row CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
                "{id: row.id}), (e:_Node:Person {id: row.ada, name: 'Ada', "
                "merge_key: 'Person:ada', merge_count: 1, source_chunk_ids: []}), "
                "(o:_Node:Organization {id: row.beacon, name: 'Beacon Inc', "
                "merge_key: 'Organization:beacon inc', merge_count: 1, "
                "source_chunk_ids: []}), (amb:_Node:Person {id: row.ambiguous, "
                "name: 'Beacon', merge_key: 'Person:beacon', merge_count: 1, "
                "source_chunk_ids: []}), (amb_org:_Node:Organization "
                "{id: row.ambiguous_org, name: 'Beacon', merge_key: "
                "'Organization:beacon', merge_count: 1, source_chunk_ids: []}) "
                "WITH row MATCH (e:_Node {id: row.ada}), (o:_Node {id: row.beacon}), "
                "(amb:_Node {id: row.ambiguous}), "
                "(amb_org:_Node {id: row.ambiguous_org}) "
                "CREATE (a:_MergeAlias {merge_key: 'Person:ada', entity_id: row.ada}), "
                "(b:_MergeAlias {merge_key: 'Organization:beacon inc', "
                "entity_id: row.beacon}), "
                "(x:_MergeAlias {merge_key: 'Person:beacon', "
                "entity_id: row.ambiguous}), "
                "(y:_MergeAlias {merge_key: 'Organization:beacon', "
                "entity_id: row.ambiguous_org})",
                {
                    "rows": [
                        {
                            "id": str(ids["chunk_relation"]),
                            "ada": str(ids["ada"]),
                            "beacon": str(ids["beacon"]),
                            "ambiguous": str(ids["ambiguous"]),
                            "ambiguous_org": str(ids["ambiguous_org"]),
                        }
                    ]
                },
            )
            # Every candidate needs a stored evidence chunk.
            for chunk_name in ("chunk_property", "chunk_rejected", "chunk_prunable"):
                await store.execute_write(
                    f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $id}})",
                    {"id": str(ids[chunk_name])},
                )
            await store.upsert_candidates(records)

            rejected = await reject_candidates(store, keys=[records[3].key])
            assert rejected.changed == [records[3].key]
            await store.upsert_candidates([records[3]])
            rejected_again = await list_candidates(
                store, CandidateQuery(label="ReviewRejected", state="rejected")
            )
            assert len(rejected_again) == 1
            assert rejected_again[0].state == "rejected"
            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[
                    ids["relation"],
                    ids["property"],
                    ids["ambiguous_relation"],
                    ids["rejected"],
                ],
                output=patch_path,
                type_descriptions={
                    "relation": {"MENTORS": "A person mentors another."}
                },
            )
            assert set(approval.outcome.changed) == {records[0].key, records[1].key}
            assert (
                approval.outcome.skipped[str(ids["ambiguous_relation"])]
                == "endpoint_ambiguous"
            )
            assert approval.outcome.skipped[str(ids["rejected"])] == "state is rejected"
            patch = read_patch(patch_path)
            assert patch == approval.patch
            assert patch.additions["relations"] == [
                {
                    "label": "MENTORS",
                    "description": "A person mentors another.",
                    "patterns": [["Person", "Organization"]],
                }
            ]
            assert [(item.entity, item.name) for item in patch.add_properties] == [
                ("Person", "review_score")
            ]

            dry_run = await prune_candidates(store, include_rejected=True)
            assert (dry_run.matched, dry_run.deleted, dry_run.applied) == (1, 0, False)
            applied = await prune_candidates(store, include_rejected=True, apply=True)
            assert (applied.matched, applied.deleted, applied.applied) == (1, 1, True)
            states = await store.execute_read(
                "MATCH (c:Candidate) WHERE c.id IN $ids "
                "RETURN c.id AS id, c.state AS state",
                {
                    "ids": [
                        str(ids[name]) for name in ("relation", "property", "rejected")
                    ]
                },
            )
            assert {row["id"]: row["state"] for row in states} == {
                str(ids["relation"]): "approved",
                str(ids["property"]): "approved",
            }

            with pytest.raises(PatchNotAppliedError):
                await graph.convert_candidates(patch)
            still_approved = await store.execute_read(
                "MATCH (c:Candidate) WHERE c.id IN $ids RETURN count(c) AS count",
                {"ids": [str(ids["relation"]), str(ids["property"])]},
            )
            assert still_approved == [{"count": 2}]

            overlay = {
                "entities": [
                    {
                        "label": "Person",
                        "override": True,
                        "properties": {"review_score": {"type": "integer"}},
                    }
                ],
                "relations": patch.additions["relations"],
            }
            updated_schema = load_schema(overlay, extends=DEFAULT_SCHEMA)
            assert {entity.label for entity in updated_schema.entities} >= {
                "Person",
                "Organization",
                "Location",
            }
            assert updated_schema.allows("MENTORS", "Person", "Organization")
            updated_graph = await Graph.open(
                schema=updated_schema,
                graph_store=store,
                embedder=_ReviewEmbedder(),
                extractor=_ReviewExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
            converted = await updated_graph.convert_candidates(patch_path)
            assert (converted.created_relations, converted.set_properties) == (1, 1)
            report_path.write_text(
                converted.model_dump_json(indent=2), encoding="utf-8"
            )
            assert report_path.is_file()
            relation_rows = await store.execute_read(
                "MATCH (a:_Node {id: $ada})-[r:MENTORS]->(b:_Node {id: $beacon}) "
                "RETURN r.source_chunk_ids AS evidence",
                {"ada": str(ids["ada"]), "beacon": str(ids["beacon"])},
            )
            assert relation_rows == [{"evidence": [str(ids["chunk_relation"])]}]
            property_rows = await store.execute_read(
                "MATCH (e:_Node:Person {id: $ada}) RETURN e.review_score AS score",
                {"ada": str(ids["ada"])},
            )
            assert property_rows == [{"score": 42}]
            repeated = await updated_graph.convert_candidates(patch_path)
            assert (repeated.created_relations, repeated.set_properties) == (0, 0)
        finally:
            await store.execute_write(
                "MATCH (n) WHERE n.id IN $ids DETACH DELETE n",
                {"ids": [str(value) for value in ids.values()]},
            )
            await store.execute_write(
                "MATCH (a:_MergeAlias) WHERE a.entity_id IN $ids DELETE a",
                {
                    "ids": [
                        str(ids[name])
                        for name in ("ada", "beacon", "ambiguous", "ambiguous_org")
                    ]
                },
            )
            await store.close()

    async def test_new_types_need_descriptions_and_batch_their_relation(self) -> None:
        """A new type stays pending without a description, and its relation waits."""
        store = build_test_store()
        await store.connect()
        chunk_id, acme_id = uuid4(), uuid4()
        component = CandidateRecord(
            kind="entity",
            label="Component",
            text="Rotor",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        supplies = CandidateRecord(
            kind="relation",
            label="SUPPLIES_PART",
            source_entity_id=acme_id,
            source_label="Organization",
            source_text="Acme",
            target_text="Rotor",
            target_label="Component",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(a:_Node:Organization {id: $acme, name: 'Acme', "
                "merge_key: 'Organization:acme', merge_count: 1, "
                "source_chunk_ids: []})",
                {"chunk": str(chunk_id), "acme": str(acme_id)},
            )
            await store.upsert_candidates([component, supplies])

            undescribed = await approve_candidates(
                store, DEFAULT_SCHEMA, candidate_ids=[component.id, supplies.id]
            )

            assert undescribed.outcome.changed == []
            assert undescribed.outcome.skipped == {
                str(component.id): "description_required",
                str(supplies.id): "description_required",
            }
            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[component.id, supplies.id],
                type_descriptions={
                    "entity": {"Component": "A part that a supplier makes."},
                    "relation": {"SUPPLIES_PART": "A supplier provides a part."},
                },
            )

            assert set(approval.outcome.changed) == {component.key, supplies.key}
            assert approval.outcome.skipped == {}
            assert approval.patch is not None
            assert approval.patch.additions == {
                "entities": [
                    {
                        "label": "Component",
                        "description": "A part that a supplier makes.",
                    }
                ],
                "relations": [
                    {
                        "label": "SUPPLIES_PART",
                        "description": "A supplier provides a part.",
                        "patterns": [["Organization", "Component"]],
                    }
                ],
            }
            rows = await store.execute_read(
                "MATCH (c:Candidate) WHERE c.id IN $ids "
                "RETURN c.label AS label, c.state AS state, "
                "c.target_entity_id AS target",
                {"ids": [str(component.id), str(supplies.id)]},
            )
            assert sorted(
                (row["label"], row["state"], row["target"]) for row in rows
            ) == [
                ("Component", "approved", None),
                ("SUPPLIES_PART", "approved", None),
            ]
        finally:
            await store.close()

    async def test_batch_relation_connects_to_entity_converted_in_same_run(
        self,
    ) -> None:
        """A relation naming an entity approved with it links to that entity."""
        store = build_test_store()
        await store.connect()
        chunk_id, acme_id = uuid4(), uuid4()
        rotor = CandidateRecord(
            kind="entity",
            label="Component",
            text="Rotor",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        supplies = CandidateRecord(
            kind="relation",
            label="SUPPLIES_PART",
            source_entity_id=acme_id,
            source_label="Organization",
            source_text="Acme",
            target_text="Rotor",
            target_label="Component",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(a:_Node:Organization {id: $acme, name: 'Acme', "
                "merge_key: 'Organization:acme', merge_count: 1, "
                "source_chunk_ids: []})",
                {"chunk": str(chunk_id), "acme": str(acme_id)},
            )
            await store.upsert_candidates([rotor, supplies])
            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[rotor.id, supplies.id],
                type_descriptions={
                    "entity": {"Component": "A part that a supplier makes."},
                    "relation": {"SUPPLIES_PART": "A supplier provides a part."},
                },
            )
            assert approval.outcome.skipped == {}
            assert approval.patch is not None
            updated_schema = load_schema(
                {
                    "entities": approval.patch.additions["entities"],
                    "relations": approval.patch.additions["relations"],
                },
                extends=DEFAULT_SCHEMA,
            )
            graph = await Graph.open(
                schema=updated_schema,
                graph_store=store,
                embedder=_ReviewEmbedder(),
                extractor=_ReviewExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )

            converted = await graph.convert_candidates(approval.patch)

            assert (
                converted.converted_entities,
                converted.created_relations,
                converted.skipped,
            ) == (1, 1, {})
            edges = await store.execute_read(
                "MATCH (a:_Node {id: $acme})-[r:SUPPLIES_PART]->"
                "(c:_Node:Component) "
                "RETURN c.id AS target, r.source_chunk_ids AS evidence",
                {"acme": str(acme_id)},
            )
            assert edges == [{"target": str(rotor.id), "evidence": [str(chunk_id)]}]

            repeated = await graph.convert_candidates(approval.patch)

            assert (repeated.converted_entities, repeated.created_relations) == (0, 0)
            edge_count = await store.execute_read(
                "MATCH ()-[r:SUPPLIES_PART]->() RETURN count(r) AS count"
            )
            assert edge_count == [{"count": 1}]
        finally:
            await store.close()

    async def test_relation_waits_for_its_entity_then_uses_the_stored_owner(
        self,
    ) -> None:
        """A relation converted before its entity connects once the entity exists."""
        store = build_test_store()
        await store.connect()
        chunk_id, acme_id = uuid4(), uuid4()
        rotor = CandidateRecord(
            kind="entity",
            label="Component",
            text="Rotor",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        supplies = CandidateRecord(
            kind="relation",
            label="SUPPLIES_PART",
            source_entity_id=acme_id,
            source_label="Organization",
            source_text="Acme",
            target_text="Rotor",
            target_label="Component",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(a:_Node:Organization {id: $acme, name: 'Acme', "
                "merge_key: 'Organization:acme', merge_count: 1, "
                "source_chunk_ids: []})",
                {"chunk": str(chunk_id), "acme": str(acme_id)},
            )
            await store.upsert_candidates([rotor, supplies])
            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[rotor.id, supplies.id],
                type_descriptions={
                    "entity": {"Component": "A part that a supplier makes."},
                    "relation": {"SUPPLIES_PART": "A supplier provides a part."},
                },
            )
            assert approval.patch is not None
            updated_schema = load_schema(
                {
                    "entities": approval.patch.additions["entities"],
                    "relations": approval.patch.additions["relations"],
                },
                extends=DEFAULT_SCHEMA,
            )
            graph = await Graph.open(
                schema=updated_schema,
                graph_store=store,
                embedder=_ReviewEmbedder(),
                extractor=_ReviewExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
            relation_only = approval.patch.model_copy(
                update={"candidate_ids": [supplies.id]}
            )
            entity_only = approval.patch.model_copy(
                update={"candidate_ids": [rotor.id]}
            )

            waiting = await graph.convert_candidates(relation_only)

            assert waiting.skipped == {str(supplies.id): "endpoint_missing"}
            states = await store.execute_read(
                "MATCH (c:Candidate {id: $id}) RETURN c.state AS state",
                {"id": str(supplies.id)},
            )
            assert states == [{"state": "approved"}]

            entity_conversion = await graph.convert_candidates(entity_only)
            assert entity_conversion.converted_entities == 1

            connected = await graph.convert_candidates(relation_only)

            assert (connected.created_relations, connected.skipped) == (1, {})
            edges = await store.execute_read(
                "MATCH (a:_Node {id: $acme})-[r:SUPPLIES_PART]->"
                "(c:_Node:Component) RETURN c.id AS target",
                {"acme": str(acme_id)},
            )
            assert edges == [{"target": str(rotor.id)}]
        finally:
            await store.close()

    async def test_batch_property_sets_value_on_entity_converted_in_same_run(
        self,
    ) -> None:
        """A property whose holder is approved with it lands on that entity."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        grace = CandidateRecord(
            kind="entity",
            label="Person",
            text="Grace",
            reason="entity_band",
            confidence=0.4,
            chunk_id=chunk_id,
        )
        score = CandidateRecord(
            kind="property",
            label="review_score",
            text="42",
            source_text="Grace",
            source_label="Person",
            reason="property",
            confidence=0.7,
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([grace, score])
            approval = await approve_candidates(
                store, DEFAULT_SCHEMA, candidate_ids=[grace.id, score.id]
            )
            assert approval.outcome.skipped == {}
            assert approval.patch is not None
            updated_schema = load_schema(
                {
                    "entities": [
                        {
                            "label": "Person",
                            "override": True,
                            "properties": {"review_score": {"type": "integer"}},
                        }
                    ],
                    "relations": [],
                },
                extends=DEFAULT_SCHEMA,
            )
            graph = await Graph.open(
                schema=updated_schema,
                graph_store=store,
                embedder=_ReviewEmbedder(),
                extractor=_ReviewExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )

            converted = await graph.convert_candidates(approval.patch)

            assert (converted.converted_entities, converted.set_properties) == (1, 1)
            values = await store.execute_read(
                "MATCH (e:_Node:Person {id: $id}) RETURN e.review_score AS score",
                {"id": str(grace.id)},
            )
            assert values == [{"score": 42}]

            repeated = await graph.convert_candidates(approval.patch)

            assert (repeated.converted_entities, repeated.set_properties) == (0, 0)
        finally:
            await store.close()

    async def test_batch_approval_keeps_properties_and_prefers_stored_entities(
        self,
    ) -> None:
        """A stored entity wins over a proposed twin, and properties need no text."""
        store = build_test_store()
        await store.connect()
        chunk_id, ada_id, acme_id = uuid4(), uuid4(), uuid4()
        twin = CandidateRecord(
            kind="entity",
            label="Organization",
            text="Acme",
            reason="entity_band",
            confidence=0.4,
            chunk_id=chunk_id,
        )
        employment = CandidateRecord(
            kind="relation",
            label="WORKS_FOR",
            source_entity_id=ada_id,
            source_label="Person",
            source_text="Ada",
            target_text="Acme",
            target_label="Organization",
            reason="unresolved_endpoint",
            confidence=0.8,
            chunk_id=chunk_id,
        )
        score = CandidateRecord(
            kind="property",
            label="review_score",
            text="42",
            source_entity_id=ada_id,
            source_label="Person",
            reason="property",
            confidence=0.7,
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(p:_Node:Person {id: $ada, name: 'Ada', "
                "merge_key: 'Person:ada', merge_count: 1, source_chunk_ids: []}), "
                "(a:_Node:Organization {id: $acme, name: 'Acme', "
                "merge_key: 'Organization:acme', merge_count: 1, "
                "source_chunk_ids: []}), "
                "(:_MergeAlias {merge_key: 'Organization:acme', entity_id: $acme})",
                {"chunk": str(chunk_id), "ada": str(ada_id), "acme": str(acme_id)},
            )
            await store.upsert_candidates([twin, employment, score])

            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[twin.id, employment.id, score.id],
            )

            assert approval.outcome.skipped == {}
            rows = await store.execute_read(
                "MATCH (c:Candidate {id: $id}) RETURN c.target_entity_id AS target",
                {"id": str(employment.id)},
            )
            assert rows == [{"target": str(acme_id)}]
        finally:
            await store.close()

    async def test_rename_moves_only_endpoints_that_name_the_moved_group(
        self,
    ) -> None:
        """A rename changes its group and the endpoints that name it, not others."""
        store = build_test_store()
        await store.connect()
        chunk_id, acme_id = uuid4(), uuid4()
        rotor = CandidateRecord(
            kind="entity",
            label="Component",
            text="Rotor",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        spring = CandidateRecord(
            kind="entity",
            label="Component",
            text="Spring",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        rotor_supply = CandidateRecord(
            kind="relation",
            label="SUPPLIES_PART",
            source_entity_id=acme_id,
            source_label="Organization",
            source_text="Acme",
            target_text="Rotor",
            target_label="Component",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        spring_supply = rotor_supply.model_copy(
            update={"id": uuid4(), "target_text": "Spring"}
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(a:_Node:Organization {id: $acme, name: 'Acme', "
                "merge_key: 'Organization:acme', merge_count: 1, "
                "source_chunk_ids: []})",
                {"chunk": str(chunk_id), "acme": str(acme_id)},
            )
            await store.upsert_candidates([rotor, spring, rotor_supply, spring_supply])
            await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[spring.id],
                type_descriptions={"entity": {"Component": "A part."}},
            )

            outcome = await relabel_candidates(
                store, kind="entity", from_label="Component", to_label="Part"
            )

            assert outcome.changed == [rotor.key]
            assert outcome.skipped == {}
            rows = await store.execute_read(
                "MATCH (c:Candidate) WHERE c.id IN $ids "
                "RETURN c.id AS id, c.label AS label, c.key AS key, "
                "c.state AS state, c.target_label AS target_label",
                {
                    "ids": [
                        str(rotor.id),
                        str(spring.id),
                        str(rotor_supply.id),
                        str(spring_supply.id),
                    ]
                },
            )
            by_id = {row["id"]: row for row in rows}
            assert by_id[str(rotor.id)]["label"] == "Part"
            assert by_id[str(rotor.id)]["key"] == "entity|part|rotor"
            assert by_id[str(rotor.id)]["state"] == "pending"
            assert by_id[str(rotor_supply.id)]["target_label"] == "Part"
            assert by_id[str(spring.id)]["label"] == "Component"
            assert by_id[str(spring.id)]["state"] == "approved"
            assert by_id[str(spring_supply.id)]["target_label"] == "Component"
        finally:
            await store.close()

    async def test_rename_refuses_a_destination_that_was_reviewed(self) -> None:
        """A pending group does not move onto an approved or rejected key."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        pending = CandidateRecord(
            kind="entity",
            label="Component",
            text="Gizmo",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        reviewed = pending.model_copy(update={"id": uuid4(), "label": "Part"})
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([pending, reviewed])
            await reject_candidates(store, keys=[reviewed.key])

            outcome = await relabel_candidates(
                store, kind="entity", from_label="Component", to_label="Part"
            )

            assert outcome.changed == []
            assert outcome.skipped == {
                pending.key: "destination is approved or rejected"
            }
            rows = await store.execute_read(
                "MATCH (c:Candidate {id: $id}) RETURN c.label AS label, "
                "c.state AS state",
                {"id": str(pending.id)},
            )
            assert rows == [{"label": "Component", "state": "pending"}]
        finally:
            await store.close()

    async def test_candidate_patch_caps_descriptions_like_approval(self) -> None:
        """The patch builder limits type descriptions the same way approval does."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        rotor = CandidateRecord(
            kind="entity",
            label="Component",
            text="Rotor",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([rotor])
            await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[rotor.id],
                type_descriptions={"entity": {"Component": "A part."}},
            )

            patch = await candidate_patch(
                store,
                DEFAULT_SCHEMA,
                ids=[rotor.id],
                type_descriptions={"entity": {"Component": "x" * 600}},
            )

            assert patch.additions["entities"] == [
                {"label": "Component", "description": "x" * 500}
            ]
        finally:
            await store.close()

    async def test_rename_respects_a_reviewed_relation_stored_under_text_key(
        self,
    ) -> None:
        """A rename onto an approved relation's stored key is refused."""
        store = build_test_store()
        await store.connect()
        chunk_id, ada_id, beacon_id = uuid4(), uuid4(), uuid4()
        reviewed = CandidateRecord(
            kind="relation",
            label="MENTORS",
            source_text="Ada",
            source_label="Person",
            target_text="Beacon",
            target_label="Organization",
            reason="unresolved_endpoint",
            chunk_id=chunk_id,
        )
        pending = reviewed.model_copy(update={"id": uuid4(), "label": "MENTOR"})
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(p:_Node:Person {id: $ada, name: 'Ada', "
                "merge_key: 'Person:ada', merge_count: 1, source_chunk_ids: []}), "
                "(o:_Node:Organization {id: $beacon, name: 'Beacon', "
                "merge_key: 'Organization:beacon', merge_count: 1, "
                "source_chunk_ids: []}), "
                "(:_MergeAlias {merge_key: 'Person:ada', entity_id: $ada}), "
                "(:_MergeAlias {merge_key: 'Organization:beacon', entity_id: $beacon})",
                {
                    "chunk": str(chunk_id),
                    "ada": str(ada_id),
                    "beacon": str(beacon_id),
                },
            )
            await store.upsert_candidates([reviewed, pending])
            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[reviewed.id],
                type_descriptions={"relation": {"MENTORS": "A person mentors."}},
            )
            assert approval.outcome.changed == [reviewed.key]

            outcome = await relabel_candidates(
                store, kind="relation", from_label="MENTOR", to_label="MENTORS"
            )

            assert outcome.changed == []
            assert outcome.skipped == {
                pending.key: "destination is approved or rejected"
            }
            rows = await store.execute_read(
                "MATCH (c:Candidate {id: $id}) RETURN c.label AS label, "
                "c.state AS state",
                {"id": str(pending.id)},
            )
            assert rows == [{"label": "MENTOR", "state": "pending"}]
        finally:
            await store.close()

    async def test_proposal_merged_into_declared_type_group_stays_visible(
        self,
    ) -> None:
        """A group with a proposal stays listed when a band record sorts first."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        band = CandidateRecord(
            id=UUID(int=1),
            kind="entity",
            label="Organization",
            text="Acme",
            reason="entity_band",
            confidence=0.4,
            chunk_id=chunk_id,
        )
        proposal = CandidateRecord(
            id=UUID(int=2),
            kind="entity",
            label="Company",
            text="Acme",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([band, proposal])
            await relabel_candidates(
                store, kind="entity", from_label="Company", to_label="Organization"
            )

            listed = await list_candidates(
                store,
                CandidateQuery(kind="entity", label="Organization"),
                schema=DEFAULT_SCHEMA,
            )

            assert [group.key for group in listed] == ["entity|organization|acme"]
        finally:
            await store.close()

    async def test_group_with_an_unresolvable_member_is_not_approved(self) -> None:
        """Approving a group checks every member, not only the selected records."""
        store = build_test_store()
        await store.connect()
        chunk_id, acme_id = uuid4(), uuid4()
        rotor = CandidateRecord(
            kind="entity",
            label="Component",
            text="Rotor",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        supplies = CandidateRecord(
            kind="relation",
            label="SUPPLIES_PART",
            source_entity_id=acme_id,
            source_label="Organization",
            source_text="Acme",
            target_text="Rotor",
            target_label="Component",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        sibling = supplies.model_copy(update={"id": uuid4(), "target_label": "Widget"})
        assert sibling.key == supplies.key
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}}), "
                "(a:_Node:Organization {id: $acme, name: 'Acme', "
                "merge_key: 'Organization:acme', merge_count: 1, "
                "source_chunk_ids: []}), "
                "(:_MergeAlias {merge_key: 'Organization:acme', entity_id: $acme})",
                {"chunk": str(chunk_id), "acme": str(acme_id)},
            )
            await store.upsert_candidates([rotor, supplies, sibling])

            approval = await approve_candidates(
                store,
                DEFAULT_SCHEMA,
                candidate_ids=[rotor.id, supplies.id],
                type_descriptions={
                    "entity": {"Component": "A part that a supplier makes."},
                    "relation": {"SUPPLIES_PART": "A supplier provides a part."},
                },
            )

            assert approval.outcome.changed == [rotor.key]
            assert approval.outcome.skipped == {str(supplies.id): "endpoint_unresolved"}
            assert approval.patch is not None
            assert approval.patch.additions["relations"] == []
            states = await store.execute_read(
                "MATCH (c:Candidate) WHERE c.id IN $ids "
                "RETURN c.id AS id, c.state AS state",
                {"ids": [str(supplies.id), str(sibling.id)]},
            )
            assert sorted((row["id"], row["state"]) for row in states) == sorted(
                [(str(supplies.id), "pending"), (str(sibling.id), "pending")]
            )
        finally:
            await store.close()

    async def test_approval_skips_a_candidate_reviewed_after_selection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A concurrent rejection does not abort approval of the rest of the batch."""
        store = build_test_store()
        async with store:
            chunk_id = uuid4()
            first = CandidateRecord(
                kind="entity",
                label="Organization",
                text="Acme",
                reason="entity_band",
                chunk_id=chunk_id,
            )
            second = first.model_copy(update={"id": uuid4(), "text": "Globex"})
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([first, second])
            original_read = store.execute_read
            reject_fired = False

            async def reject_after_selection(query, parameters=None):
                nonlocal reject_fired
                rows = await original_read(query, parameters)
                if not reject_fired:
                    reject_fired = True
                    await reject_candidates(store, keys=[first.key])
                return rows

            monkeypatch.setattr(store, "execute_read", reject_after_selection)

            approval = await approve_candidates(
                store, DEFAULT_SCHEMA, candidate_ids=[first.id, second.id]
            )

            assert approval.outcome.changed == [second.key]
            assert approval.outcome.skipped == {str(first.id): "no longer pending"}
            assert approval.patch is not None
            assert approval.patch.candidate_ids == [second.id]

    async def test_rename_refuses_destination_rejected_after_it_was_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A destination rejected by another reviewer mid-rename is not written onto."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        source = CandidateRecord(
            kind="entity",
            label="Gadget",
            text="Lamp",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        destination = source.model_copy(update={"id": uuid4(), "label": "Item"})
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([source, destination])
            run_in_transaction = store.run_in_transaction

            async def reject_after_read(work):
                async def work_with_concurrent_reject(transaction):
                    read = transaction.execute_read

                    async def read_then_reject(query, params):
                        rows = await read(query, params)
                        await reject_candidates(store, keys=[destination.key])
                        return rows

                    monkeypatch.setattr(transaction, "execute_read", read_then_reject)
                    return await work(transaction)

                return await run_in_transaction(work_with_concurrent_reject)

            monkeypatch.setattr(store, "run_in_transaction", reject_after_read)

            outcome = await relabel_candidates(
                store, kind="entity", from_label="Gadget", to_label="Item"
            )

            assert outcome.changed == []
            assert outcome.skipped == {
                source.key: "destination is approved or rejected"
            }
            rows = await store.execute_read(
                "MATCH (c:Candidate {id: $id}) RETURN c.label AS label, "
                "c.state AS state",
                {"id": str(source.id)},
            )
            assert rows == [{"label": "Gadget", "state": "pending"}]
        finally:
            await store.close()

    async def test_renamed_candidate_stays_visible_under_declared_type(self) -> None:
        """A proposal renamed to a declared type is listed and approvable."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        lever = CandidateRecord(
            kind="entity",
            label="Component",
            text="Lever",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([lever])

            await relabel_candidates(
                store, kind="entity", from_label="Component", to_label="Person"
            )
            listed = await list_candidates(
                store,
                CandidateQuery(kind="entity", label="Person"),
                schema=DEFAULT_SCHEMA,
            )
            approval = await approve_candidates(
                store, DEFAULT_SCHEMA, candidate_ids=[lever.id]
            )

            assert [group.key for group in listed] == ["entity|person|lever"]
            assert approval.outcome.changed == ["entity|person|lever"]
            assert approval.patch is not None
            assert approval.patch.additions["entities"] == []
        finally:
            await store.close()


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestRenamedRelationReview:
    """A relation renamed to a declared type still reaches a reviewer."""

    async def test_renamed_relation_stays_visible_under_declared_type(self) -> None:
        """A proposed relation renamed to a declared type is listed."""
        store = build_test_store()
        await store.connect()
        chunk_id = uuid4()
        employs = CandidateRecord(
            kind="relation",
            label="EMPLOYED_AT",
            source_text="Ada",
            source_label="Person",
            target_text="Acme",
            target_label="Organization",
            reason="proposed_type",
            chunk_id=chunk_id,
        )
        try:
            await store.execute_write(
                f"CREATE (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk}})",
                {"chunk": str(chunk_id)},
            )
            await store.upsert_candidates([employs])

            await relabel_candidates(
                store, kind="relation", from_label="EMPLOYED_AT", to_label="WORKS_FOR"
            )
            listed = await list_candidates(
                store,
                CandidateQuery(kind="relation", label="WORKS_FOR"),
                schema=DEFAULT_SCHEMA,
            )

            assert [group.candidate.label for group in listed] == ["WORKS_FOR"]
        finally:
            await store.close()


class _ReviewEmbedder(Embedder):
    """Provide deterministic vectors for Graph.open without external services."""

    model = "candidate-review-test"

    async def dimensions(self) -> int:
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]


class _ReviewExtractor(Extractor):
    """Provide the extractor slot required by Graph.open."""

    async def extract(self, chunk, schema: GraphSchema) -> ExtractionResult:
        return ExtractionResult(entities=[], relations=[], extractor_name="test")
