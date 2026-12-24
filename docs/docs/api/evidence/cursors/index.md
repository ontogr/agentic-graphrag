---
title: agrag.evidence.cursors
sidebar_label: cursors
---

# `agrag.evidence.cursors` \{#agrag-evidence-cursors}

Continue a search or a list from where an earlier page of it ended.

A cursor names a request, a place and the content that the request gave. The next
page runs the request again and is returned only when the content is the same, so
pages of any size never repeat or skip a record.

**Classes:**

- [**Page**](Page.md) – Part of a list.
- [**SearchCursorError**](SearchCursorError.md) – A cursor that cannot continue the search or list it was passed to.

**Functions:**

- [**cursor_request**](cursor_request.md) – Return the digest of the request that a list cursor belongs to.
- [**digest**](digest.md) – Return a short digest of a JSON value, for comparison only.
- [**take_page**](take_page.md) – Return one page of a complete list in a fixed order.
