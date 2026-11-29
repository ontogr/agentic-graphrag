---
name: agrag-decisions-history
description: "Create and read tasks, events, steps and decisions in the configured project."
---

# Decisions and history

Create a task with `create_task`. Add work with `set_step` and record what happened with `record_event`. Read the record with `get_task`, `list_steps`, `list_events` and `fetch_event`.

Record an outcome with `record_decision`. Change a decision with `supersede_decision`, `reaffirm_decision` or `continue_decision_review`. Find decisions with `search_decisions`, `list_decisions`, `get_decision`, `list_decisions_for_review` and `list_support_history`. Check conflicting records with `list_conflicts`.

A decision's support must be a passage that `fetch_evidence` returned in this session. History reads hide items that rest on documents outside the configured scope.

References:

- `references/write-rules.md` covers support rules and request ids.
