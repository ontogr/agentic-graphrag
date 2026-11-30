# Confirmation flow

Every destructive tool previews the change before it applies it. The preview shows what will be removed or replaced and a revision.

If the client declares form elicitation, the server asks the user to confirm. The change is applied only after the user agrees.

Without form elicitation, the first call returns a preview and a `confirmation_token`. Send a second call with the same arguments and the token. The token is bound to the tool, the arguments, the scope and the preview. It expires after ten minutes and works once. If the stored data changed after the preview, the second call is refused and you must get a new preview and token.

A token is not an authorization check on the model. Confirm that the preview matches what the user asked for before the second call.
