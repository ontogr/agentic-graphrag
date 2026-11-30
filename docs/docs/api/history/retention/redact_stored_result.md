---
title: agrag.history.retention.redact_stored_result
sidebar_label: redact_stored_result
---

# `agrag.history.retention.redact_stored_result` \{#agrag-history-retention-redact_stored_result}

```python
redact_stored_result(operation:str, result_json:str, marker:str, redacted_at:str | None) -> str
```

Remove redacted text from a serialized write result.

Event payloads become the marker and keep the redaction time. Decision text
and explanations become empty, while identities and hashes stay as they
were. An operation without removable text is returned unchanged.

**Parameters:**

- **operation** (<code>str</code>) – The stored `Request.operation` of the result.
- **result_json** (<code>str</code>) – The stored serialized result.
- **marker** (<code>str</code>) – The replacement text for a redacted event payload.
- **redacted_at** (<code>str | None</code>) – The event's redaction time, or None when no event is
  redacted.

**Returns:**

- <code>str</code> – Serialized result safe to replay after redaction.
