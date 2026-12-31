---
title: agrag.common.data_models.expansion.RecordRef
sidebar_label: RecordRef
---

# `agrag.common.data_models.expansion.RecordRef` \{#agrag-common-data_models-expansion-RecordRef}

```python
RecordRef = Annotated[EntityRef | RelationshipRef | ClaimRef | PassageRef | DocumentRef, Field(discriminator='kind')]
```
