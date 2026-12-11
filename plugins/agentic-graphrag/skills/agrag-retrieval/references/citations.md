# Citations

Pass the user's original question as `question` and the whole draft as `draft` to `agrag_check_citations`. Put each evidence id in square brackets before the sentence's final punctuation.

The server returns the numbered answer and Sources list as `answer_markdown`. The `summary` includes the question, `answer_status`, uncited sentences and the numbered sources. `answered` means every sentence has a valid citation. `partial` means at least one cited and one uncited sentence. `not_found` means no valid citation.

If any citation needs repair, `answer_markdown` is null. Follow the next step in each entry of `problems` and check the draft again.

| Verdict | Next step |
| --- | --- |
| `not_fetched` | Fetch it with `agrag_fetch_evidence` and check again. |
| `unavailable` | Remove the claim or cite another passage. |
| `malformed` | Copy the id exactly from a search or fetch result. |
| `failed` | Retry. |

A `valid` verdict means the passage was fetched in scope. Read the passage to confirm it supports the claim. Use the references the server renders.
