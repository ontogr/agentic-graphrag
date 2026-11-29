# Write rules

A decision's support must be a passage that `fetch_evidence` returned in this session. A search hit is not enough. A write that names support outside the configured scope is refused.

History reads hide tasks, events and decisions that rest on documents outside the scope. A hidden item is not evidence that the item is absent.

Every write tool takes a `request_id`. Reuse the same id when you retry the same request. The server records the id, so a retry does not create a second item. Use a new id for a different request.
