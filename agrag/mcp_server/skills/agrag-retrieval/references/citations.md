# Citations

`check_citations` returns one verdict for each cited id.

- `valid`: The id is in scope and its text was fetched in this session.
- `not_fetched`: The id is in scope, but no complete fetch returned it.
- `unavailable`: The id names a document outside the configured scope.
- `malformed`: The id does not decode.

A valid verdict shows that the text was fetched. It does not show that the text supports the claim. Read the passage before you rely on it.

`fetch_evidence` gives each complete fetch a `citation_markdown` field. Use it for the reference line. An absolute HTTP(S) source URI becomes a Markdown link. Other sources, including local file paths, appear as text. Never build an address from an evidence id or a document key.

Number the references in the order you use them. Add a Sources list at the end of the answer.
