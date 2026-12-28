---
title: agrag.common.data_models.inspection.EntityCategory
sidebar_label: EntityCategory
---

# `agrag.common.data_models.inspection.EntityCategory` \{#agrag-common-data_models-inspection-EntityCategory}

Bases: <code>StrEnum</code>

What can be read about an entity.

**Attributes:**

- [**MEMBERS**](#agrag-common-data_models-inspection-EntityCategory-MEMBERS) – The stored entities that resolution joined into this one.
- [**SAME_NAME**](#agrag-common-data_models-inspection-EntityCategory-SAME_NAME) – Other entities that carry one of its names.
- [**OUTGOING**](#agrag-common-data_models-inspection-EntityCategory-OUTGOING) – Stated relations that start at it.
- [**INCOMING**](#agrag-common-data_models-inspection-EntityCategory-INCOMING) – Stated relations that end at it.
- [**SYMMETRIC**](#agrag-common-data_models-inspection-EntityCategory-SYMMETRIC) – Stated relations that hold in both directions.
- [**CLAIMS_ABOUT**](#agrag-common-data_models-inspection-EntityCategory-CLAIMS_ABOUT) – Claims that name it as a participant.
- [**CLAIMS_HELD**](#agrag-common-data_models-inspection-EntityCategory-CLAIMS_HELD) – Claims that it says, believes, plans or attempts.
- [**MENTIONS**](#agrag-common-data_models-inspection-EntityCategory-MENTIONS) – Current passages that mention it.

## `CLAIMS_ABOUT` \{#agrag-common-data_models-inspection-EntityCategory-CLAIMS_ABOUT}

```python
CLAIMS_ABOUT = 'claims_about'
```

## `CLAIMS_HELD` \{#agrag-common-data_models-inspection-EntityCategory-CLAIMS_HELD}

```python
CLAIMS_HELD = 'claims_held'
```

## `INCOMING` \{#agrag-common-data_models-inspection-EntityCategory-INCOMING}

```python
INCOMING = 'incoming'
```

## `MEMBERS` \{#agrag-common-data_models-inspection-EntityCategory-MEMBERS}

```python
MEMBERS = 'members'
```

## `MENTIONS` \{#agrag-common-data_models-inspection-EntityCategory-MENTIONS}

```python
MENTIONS = 'mentions'
```

## `OUTGOING` \{#agrag-common-data_models-inspection-EntityCategory-OUTGOING}

```python
OUTGOING = 'outgoing'
```

## `SAME_NAME` \{#agrag-common-data_models-inspection-EntityCategory-SAME_NAME}

```python
SAME_NAME = 'same_name'
```

## `SYMMETRIC` \{#agrag-common-data_models-inspection-EntityCategory-SYMMETRIC}

```python
SYMMETRIC = 'symmetric'
```
