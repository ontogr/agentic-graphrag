---
title: agrag.common.data_models.record_view.ItemStatus
sidebar_label: ItemStatus
---

# `agrag.common.data_models.record_view.ItemStatus` \{#agrag-common-data_models-record_view-ItemStatus}

Bases: <code>StrEnum</code>

What happened to one requested handle.

**Attributes:**

- [**OK**](#agrag-common-data_models-record_view-ItemStatus-OK) – The record was read whole.
- [**PARTIAL**](#agrag-common-data_models-record_view-ItemStatus-PARTIAL) – The record was read, and a part of it could not be.
- [**REPEATED**](#agrag-common-data_models-record_view-ItemStatus-REPEATED) – The same record is an earlier item of the reply.
- [**UNAVAILABLE**](#agrag-common-data_models-record_view-ItemStatus-UNAVAILABLE) – No such handle is open to the caller. A record that was never
  shown, does not exist or is out of scope gives the same answer.
- [**MALFORMED**](#agrag-common-data_models-record_view-ItemStatus-MALFORMED) – The text is not a handle.
- [**STALE**](#agrag-common-data_models-record_view-ItemStatus-STALE) – The handle belongs to an earlier view.
- [**FAILED**](#agrag-common-data_models-record_view-ItemStatus-FAILED) – The read failed and can be tried again.

## `FAILED` \{#agrag-common-data_models-record_view-ItemStatus-FAILED}

```python
FAILED = 'failed'
```

## `MALFORMED` \{#agrag-common-data_models-record_view-ItemStatus-MALFORMED}

```python
MALFORMED = 'malformed'
```

## `OK` \{#agrag-common-data_models-record_view-ItemStatus-OK}

```python
OK = 'ok'
```

## `PARTIAL` \{#agrag-common-data_models-record_view-ItemStatus-PARTIAL}

```python
PARTIAL = 'partial'
```

## `REPEATED` \{#agrag-common-data_models-record_view-ItemStatus-REPEATED}

```python
REPEATED = 'repeated'
```

## `STALE` \{#agrag-common-data_models-record_view-ItemStatus-STALE}

```python
STALE = 'stale'
```

## `UNAVAILABLE` \{#agrag-common-data_models-record_view-ItemStatus-UNAVAILABLE}

```python
UNAVAILABLE = 'unavailable'
```
