---
name: agrag-destructive
description: "Read before a destructive MCP call. Lists the destructive tools and the two confirmation paths."
---

# Destructive changes

Read this guide before a call that deletes, replaces or redacts stored data. On this server those tools are `delete_task`, `redact_event`, `reject_decision`, `delete_document`, `replace_schema`, `apply_schema_patch`, `deactivate_match`, `lift_keep_apart`, `review_candidates`, `prune_candidates`, `convert_candidates`, `apply_communities`, `consolidate_entities`, `reevaluate_matches`, `prune_vectors`.

The server shows a preview before it changes anything. If your client supports form elicitation, it asks the user to confirm. The change is applied only after the user agrees.

Without form elicitation, the first call returns a preview and a `confirmation_token`. Call the same tool again with the same arguments and the token within ten minutes. The token works once and is bound to the arguments, the scope and the preview. If the preview changes, get a new token.

A token is not a check on the model that calls the tool. Confirm that the preview matches what the user asked for before the second call.

References:

- `references/confirmation.md` covers the preview and token flow.
