# Write rules

A decision's support can take three forms. A document support names a passage that `fetch_evidence` returned in this session; a search hit is not enough. An event support names an existing event by its task name and sequence number. A decision support names an existing decision by id. `record_decision`, `supersede_decision` and `set_step` accept all three forms. `reaffirm_decision` takes `evidence_ids`, so it accepts document support only. A support that names a document outside the configured scope is refused.

History reads hide tasks, events and decisions that rest on documents outside the scope. A hidden item is not evidence that the item is absent.

The task and decision write tools take a `request_id`, except `continue_decision_review`. Reuse the same id when you retry the same request on a tool that accepts it. The server records the id, so a retry does not create a second item. Use a new id for a different request.

`continue_decision_review` takes no `request_id`; each call advances more queued work. `cancel_job` also takes no `request_id`; call it with the job id.
