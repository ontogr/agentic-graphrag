---
name: agrag-decisions-history
description: "Create and read tasks, events, steps and decisions in the configured project."
---

# Decisions and history

Create a task with `agrag_create_task`. Add work with `agrag_set_step` and record what happened with `agrag_record_event`. Read the record with `agrag_get_task`, `agrag_list_steps`, `agrag_list_events` and `agrag_fetch_event`.

Record an outcome with `agrag_record_decision`. Change a decision with `agrag_supersede_decision`, `agrag_reaffirm_decision` or `agrag_continue_decision_review`. Find decisions with `agrag_search_decisions`, `agrag_list_decisions`, `agrag_get_decision`, `agrag_list_decisions_for_review` and `agrag_list_support_history`. Check conflicting records with `agrag_list_conflicts`.

A decision's support can be a passage fetched with `agrag_fetch_evidence`, an existing event or an existing decision. Only document support needs a passage fetched in this session. `agrag_reaffirm_decision` takes document support only. History reads hide items that rest on documents outside the configured scope.

References:

- `references/write-rules.md` covers support rules and request ids.
