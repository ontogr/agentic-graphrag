---
title: agrag.evidence.claims
sidebar_label: claims
---

# `agrag.evidence.claims` \{#agrag-evidence-claims}

Read claims with their participants and the sources of their sentences.

A claim is a statement a passage makes about entities, and it is visible exactly
when its passage is. Each read takes a resolved document scope. A claim names only
the entities that a passage in scope mentions, and cites the runs of its own
sentences in the document text when the offsets can be checked against it.

**Functions:**

- [**cosine**](cosine.md) – Return the cosine similarity of two vectors, or 0.0 for a zero vector.
- [**passage_source**](passage_source.md) – Return the span id of a run, or the chunk id when offsets cannot be checked.
- [**read_claim_sentences**](read_claim_sentences.md) – Return one visible claim with the text of each of its sources, in order.
- [**read_claims**](read_claims.md) – Return the visible claims that some ids choose, without loading passage text.
- [**read_linked_claims**](read_linked_claims.md) – Return every visible claim that links one of the entities, ordered by id.
- [**read_visible_claims**](read_visible_claims.md) – Return every visible claim in scope with its stored vector, ordered by id.

**Attributes:**

- [**ClaimChoice**](ClaimChoice.md) –
