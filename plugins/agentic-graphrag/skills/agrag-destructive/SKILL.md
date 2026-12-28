---
name: agrag-destructive
description: "Read before a destructive MCP call. Lists the destructive tools and the two confirmation paths."
---

# Destructive changes

Read this guide before a call that deletes, replaces or redacts stored data. Which of these tools the server has depends on its profile:

- `full` and `retrieval-memory`: `agrag_delete_task`, `agrag_redact_event`, `agrag_reject_decision`.
- `full` and `ingestion`: `agrag_delete_document`, `agrag_replace_schema`, `agrag_deactivate_match`, `agrag_lift_keep_apart`, `agrag_apply_communities`, `agrag_consolidate_entities`, `agrag_reevaluate_matches`, `agrag_prune_vectors`.

The server shows a preview before it changes anything. If your client supports form elicitation, it asks the user to confirm. The change is applied only after the user agrees.

Without form elicitation, the first call returns a preview and a `confirmation_token`. Call the same tool again with the same arguments and the token within ten minutes. The token works once and is bound to the arguments, the scope and the preview. If the preview changes, get a new token.

A token is not a check on the model that calls the tool. Confirm that the preview matches what the user asked for before the second call.

References:

- `references/confirmation.md` covers the preview and token flow.
