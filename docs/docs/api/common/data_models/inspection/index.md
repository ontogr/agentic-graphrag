---
title: agrag.common.data_models.inspection
sidebar_label: inspection
---

# `agrag.common.data_models.inspection` \{#agrag-common-data_models-inspection}

Models for inspecting one entity, relation or claim.

An inspection returns the record and one complete inventory for each requested
category. Each kind of link stays in its own category, because a shared entity or
a shared passage does not show that two statements agree.

**Classes:**

- [**ClaimCategory**](ClaimCategory.md) – What can be read about a claim, besides the claim and its sentences.
- [**ClaimInspection**](ClaimInspection.md) – One claim with its cited sentences. Categories not requested are None.
- [**ClaimSentence**](ClaimSentence.md) – One run of sentences that a claim cites, with its exact text.
- [**EntityCategory**](EntityCategory.md) – What can be read about an entity.
- [**EntityInspection**](EntityInspection.md) – One entity. A category that was not requested is None.
- [**EntityMember**](EntityMember.md) – One stored entity of a matched group, as extraction wrote it.
- [**EntityMention**](EntityMention.md) – A current passage that mentions an entity. It need not state a relation.
- [**InspectedClaim**](InspectedClaim.md) – One claim with the text of the sentences it cites.
- [**InspectedEntity**](InspectedEntity.md) – The identity of one matched entity group.
- [**Inspection**](Inspection-ref.md) – The outcome of one inspection.
- [**Inventory**](Inventory.md) – The records of one category, all of them unless the call set a limit.
- [**QuotedClaim**](QuotedClaim.md) – A claim that cites words which a relation quotes.
- [**RelationshipCategory**](RelationshipCategory.md) – What can be read about a relation, besides the relation and its quotes.
- [**RelationshipInspection**](RelationshipInspection.md) – One stated relation with every quote. Categories not requested are None.
- [**SameNameEntity**](SameNameEntity.md) – Another entity that carries one of the names. Resolution did not join them.
- [**SharedClaim**](SharedClaim.md) – A lead: another claim about one of the same participants.

**Attributes:**

- [**RecordT**](RecordT.md) –
