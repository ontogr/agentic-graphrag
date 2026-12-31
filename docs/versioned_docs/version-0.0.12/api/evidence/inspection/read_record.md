---
title: agrag.evidence.inspection.read_record
sidebar_label: read_record
---

# `agrag.evidence.inspection.read_record` \{#agrag-evidence-inspection-read_record}

```python
read_record(kind:RecordReader[_ResultT], store:GraphStore, record_id:str, categories:Sequence[StrEnum], *, scope:frozenset[str], limit:int | None, cursor:str | None, timeout:float | None) -> _ResultT
```

Find one record, then read each requested category by itself.
