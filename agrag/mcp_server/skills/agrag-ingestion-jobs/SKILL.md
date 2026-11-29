---
name: agrag-ingestion-jobs
description: "Check the state of a long-running ingestion job or ask it to stop while adding or updating documents."
---

# Ingestion jobs

Adding or updating documents starts a job and returns its id. This server exposes job status and cancellation. Start a job with your ingestion runner.

Call `get_job` with the id to see the state and progress. Pass `wait_seconds` to hold the call open until the job finishes or the wait ends. Call `cancel_job` to ask a running job to stop at its next safe point.

One write job runs at a time in a scope. A client disconnect does not stop a job. A job that stopped before it finished is reported as interrupted. Call `get_job` before you retry an interrupted job.

Cancellation needs write access. The server refuses it when read-only mode is set.
