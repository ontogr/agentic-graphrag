"""Shared fake-store helpers for the ingestion unit tests.

``CutoverJobLeaseFake`` implements the lease protocol's query contracts on
top of any existing fake GraphStore: acquire (first claimant wins),
compare-and-swap status transitions fenced by the lease token, tag
clearing, and rollback. It also keeps the document run records that the
chunk-by-chunk save writes. Everything else is forwarded to the wrapped
store's implementation unchanged, so assertions on recorded calls keep
working.
"""

from collections.abc import Mapping
from typing import Any

from agrag.cypher.cutover_job_write import (
    acquire_lease_query,
    begin_commit_query,
    begin_rollback_query,
    claim_job_query,
    clear_pending_node_tags_query,
    commit_job_query,
    delete_pending_nodes_query,
    finish_cleaning_query,
    job_status_query,
    lock_rolling_back_job_query,
    record_parts_closed_query,
    record_replay_progress_query,
    rollback_job_query,
    start_cleaning_query,
    steal_terminal_job_query,
)
from agrag.cypher.document_runs import (
    create_run_query,
    create_units_query,
    delete_run_query,
    delete_units_query,
    read_run_query,
    read_units_query,
    runs_in_state_query,
    set_run_state_query,
    set_unit_query,
)
from agrag.cypher.entities import PENDING_TAGGED_NODE_LABELS
from agrag.cypher.relations import close_has_part_query


class CutoverJobLeaseFake:
    """Mixin adding the Cutover Job query contracts to a fake store.

    Attributes:
        closed_has_part_edges: The count the HAS_PART close reports, so a
            test can assert the number of superseded document edges
            without standing up a graph.
        persisted_jobs: The job table, keyed by document_key.
    """

    closed_has_part_edges: int
    persisted_jobs: dict[str, dict[str, Any]]
    persisted_runs: dict[str, dict[str, Any]]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Create the mixin's job and run tables before the wrapped store's init."""
        self.persisted_jobs = {}
        self.persisted_runs = {}
        self.closed_has_part_edges = 0
        super().__init__(*args, **kwargs)

    @property
    def _cutover_runs(self) -> dict[str, dict[str, Any]]:
        """The run table, created on first use for stores that skip __init__."""
        runs = getattr(self, "persisted_runs", None)
        if runs is None:
            runs = self.persisted_runs = {}
        return runs

    @property
    def _cutover_jobs(self) -> dict[str, dict[str, Any]]:
        """The job table, created on first use for stores that skip __init__."""
        jobs = getattr(self, "persisted_jobs", None)
        if jobs is None:
            jobs = self.persisted_jobs = {}
        return jobs

    def handle_cutover_query(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]] | None:
        """Run one Cutover Job query against the in-memory job table.

        Args:
            query: The Cypher text to dispatch on.
            parameters: The query's parameters.

        Returns:
            The rows the query yields, or None when ``query`` is not a
            Cutover Job query and the caller should handle it.
        """
        handler = self._handlers().get(query)
        if handler is None:
            return None
        return handler(dict(parameters or {}))

    def _handlers(self) -> dict[str, Any]:
        """Map each Cutover Job query to its in-memory implementation."""
        handlers: dict[str, Any] = {
            acquire_lease_query(track_holder=True): self._acquire,
            steal_terminal_job_query(track_holder=True): self._steal,
            begin_commit_query(): lambda p: self._transition(p, "pending", "pending"),
            commit_job_query(): lambda p: self._transition(p, "pending", "committed"),
            start_cleaning_query(): lambda p: self._transition(
                p, "committed", "cleaning"
            ),
            finish_cleaning_query(): lambda p: self._transition(p, "cleaning", "done"),
            claim_job_query(): self._claim,
            begin_rollback_query(): self._begin_rollback,
            job_status_query(): self._job_status,
            record_parts_closed_query(): lambda p: [],
            record_replay_progress_query(): lambda p: [],
            lock_rolling_back_job_query(): self._lock_rolling_back,
            rollback_job_query(): self._rollback,
            close_has_part_query(): self._close_has_part,
        }
        for label in PENDING_TAGGED_NODE_LABELS:
            handlers[clear_pending_node_tags_query(label)] = self._clear_tags
            handlers[delete_pending_nodes_query(label)] = self._delete_tagged_nodes
        handlers.update(
            {
                create_run_query(): self._create_run,
                create_units_query(): self._create_units,
                delete_units_query(): self._delete_units,
                delete_run_query(): self._delete_run,
                read_run_query(): self._read_run,
                read_units_query(): self._read_units,
                set_run_state_query(): self._set_run_state,
                set_unit_query(): self._set_unit,
                runs_in_state_query(): self._runs_in_state,
            }
        )
        return handlers

    def _run_for(self, key: object) -> dict[str, Any] | None:
        """Return the run stored under a document key, if any."""
        return self._cutover_runs.get(str(key))

    def _create_run(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Store a new running run, replacing any run of the same key."""
        key = str(params["document_key"])
        self._cutover_runs[key] = {
            "id": str(params["id"]),
            "document_key": key,
            "kind": params["kind"],
            "state": "running",
            "attempts": 0,
            "cause": None,
            "document_json": params["document_json"],
            "units": {},
        }
        return []

    def _create_units(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Add pending units to the run with the given id."""
        for run in self._cutover_runs.values():
            if run["id"] != str(params["id"]):
                continue
            for unit in params["units"]:
                run["units"][str(unit["chunk_id"])] = {
                    "chunk_id": str(unit["chunk_id"]),
                    "position": unit["position"],
                    "state": "pending",
                    "attempts": 0,
                    "error": None,
                    "staged_json": None,
                }
        return []

    def _delete_units(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Remove every unit of one key's run."""
        run = self._run_for(params["document_key"])
        if run is not None:
            run["units"].clear()
        return []

    def _delete_run(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Remove one key's run."""
        self._cutover_runs.pop(str(params["document_key"]), None)
        return []

    def _read_run(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the run row of one key, or no row."""
        run = self._run_for(params["document_key"])
        if run is None:
            return []
        return [
            {
                field: run[field]
                for field in (
                    "id",
                    "kind",
                    "state",
                    "cause",
                    "attempts",
                    "document_json",
                )
            }
        ]

    def _read_units(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Return one key's units in document order."""
        run = self._run_for(params["document_key"])
        if run is None:
            return []
        return sorted(run["units"].values(), key=lambda unit: unit["position"])

    def _set_run_state(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Set one key's run state, cause and attempt count."""
        run = self._run_for(params["document_key"])
        if run is not None:
            run.update(
                state=params["state"],
                cause=params["cause"],
                attempts=params["attempts"],
            )
        return []

    def _set_unit(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Set one unit's state, attempts, error and staged output."""
        run = self._run_for(params["document_key"])
        unit = run["units"].get(str(params["chunk_id"])) if run is not None else None
        if unit is not None:
            unit.update(
                state=params["state"],
                attempts=params["attempts"],
                error=params["error"],
                staged_json=params["staged_json"],
            )
        return []

    def _runs_in_state(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the keys of the runs in one state, in key order."""
        return [
            {"document_key": key}
            for key, run in sorted(self._cutover_runs.items())
            if run["state"] == params["state"]
        ]

    def _acquire(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """MERGE on document_key: the first claimant creates the job node."""
        key = str(params["document_key"])
        job = self._cutover_jobs.get(key)
        if job is None:
            job = {
                "id": str(params["job_id"]),
                "status": "pending",
                "verb": params["verb"],
                "lease_token": str(params["lease_token"]),
                "lease_expires_at": params["lease_expires_at"],
            }
            self._cutover_jobs[key] = job
        return [{"lease_token": job["lease_token"], "status": job["status"]}]

    def _claim(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Take a committed or cleaning job over for roll-forward."""
        for job in self._cutover_jobs.values():
            if job["id"] == str(params["job_id"]) and job["status"] in (
                "committed",
                "cleaning",
            ):
                job["status"] = "cleaning"
                job["lease_token"] = str(params["lease_token"])
                return [{"status": "cleaning"}]
        return []

    def _clear_tags(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Report the tag clear; the fake holds no tagged nodes."""
        del params
        return [{"cleared": 0}]

    def _delete_tagged_nodes(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Report the tagged-node delete; the fake holds no tagged nodes."""
        del params
        return [{"deleted": 0}]

    def _rolling_back_job(self, params: dict[str, Any]) -> dict[str, Any] | None:
        """Return the job when it is rolling back under the caller's token."""
        for job in self._cutover_jobs.values():
            if (
                job["id"] == str(params["job_id"])
                and job["status"] == "rolling_back"
                and job["lease_token"] == str(params["lease_token"])
            ):
                return job
        return None

    def _lock_rolling_back(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Confirm the rollback fence without changing the job."""
        job = self._rolling_back_job(params)
        return [] if job is None else [{"id": job["id"]}]

    def _rollback(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Mark the job rolled back only while rollback holds its token fence."""
        job = self._rolling_back_job(params)
        if job is None:
            return []
        job["status"] = "rolled_back"
        return [{"id": job["id"]}]

    def _begin_rollback(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Move a pending job into rollback when its token still matches."""
        for job in self._cutover_jobs.values():
            if (
                job["id"] == str(params["job_id"])
                and job["status"] == "pending"
                and job["lease_token"] == str(params["lease_token"])
            ):
                job["status"] = "rolling_back"
                return [{"id": job["id"]}]
        return []

    def _job_status(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the durable commit result for the requested job."""
        return [
            {
                "status": job["status"],
                "lease_token": job["lease_token"],
                "parts_closed": job.get("parts_closed"),
            }
            for job in self._cutover_jobs.values()
            if job["id"] == str(params["job_id"])
        ]

    def _close_has_part(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Report the configured superseded-edge count, recording it on the job.

        Mirrors the close statement: the first run that closes edges records the
        count on its job, and a later run returns the recorded count.
        """
        # A fake whose __init__ skipped the mixin's has no count yet.
        closed = getattr(self, "closed_has_part_edges", 0)
        job = next(
            (
                job
                for job in self._cutover_jobs.values()
                if job["id"] == str(params.get("job_id"))
            ),
            None,
        )
        if job is None:
            return [{"closed": closed}]
        if job.get("parts_closed") is None:
            job["parts_closed"] = closed
        return [{"closed": job["parts_closed"]}]

    def _steal(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Take over a job only when it is done or rolled back.

        Mirrors ``steal_terminal_job_query``: the steal adopts the new
        run's id, verb, token, and expiry, so a document that has been
        mutated before can be mutated again. Pending and rolling_back jobs
        never match, even with an expired lease.
        """
        job = self._cutover_jobs.get(str(params["document_key"]))
        if job is None:
            return []
        if job["status"] in ("done", "rolled_back"):
            job["id"] = str(params["job_id"])
            job["status"] = "pending"
            job["verb"] = params["verb"]
            job["lease_token"] = str(params["lease_token"])
            job["lease_expires_at"] = params["lease_expires_at"]
            job["parts_closed"] = None
            return [{"lease_token": job["lease_token"]}]
        return []

    def _transition(
        self, params: dict[str, Any], expected: str, nxt: str
    ) -> list[dict[str, Any]]:
        """Compare-and-swap a job's status, fenced by its lease token."""
        for job in self._cutover_jobs.values():
            if (
                job["id"] == str(params["job_id"])
                and job["lease_token"] == str(params["lease_token"])
                and job["status"] == expected
            ):
                job["status"] = nxt
                return [{"id": job["id"]}]
        return []
