---
title: agrag.evidence.links
sidebar_label: links
---

# `agrag.evidence.links` \{#agrag-evidence-links}

List the links of known records by handle, one row for each linked record.

Every call reads the graph again under the scope of the caller, and checks the view
after its reads. A cursor keeps the request and not the answer.

**Functions:**

- [**list_connections**](list_connections.md) – Return one row for each record that the graph links to each given record.
- [**load_rows**](load_rows.md) – Return the records of one page of rows. A failed read leaves its kind out.
- [**row_block**](row_block.md) – Return the row of one linked record, with its part in the link.

**Attributes:**

- [**KIND_WORDS**](KIND_WORDS.md) –
