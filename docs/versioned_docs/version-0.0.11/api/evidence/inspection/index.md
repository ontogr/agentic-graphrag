---
title: agrag.evidence.inspection
sidebar_label: inspection
---

# `agrag.evidence.inspection` \{#agrag-evidence-inspection}

Read what the graph holds about one entity, relation or claim.

Each category is read by its own queries, only when it is requested, and returned
in a fixed order, whole unless the call sets a limit. A category that fails does not
stop the others. The rules for what is visible are those of discovery. Nothing is
followed any further: a record that an inspection returns is not inspected in turn.

**Classes:**

- [**RecordReader**](RecordReader.md) – How one kind of record is read.
- [**View**](View.md) – The graph as one caller may see it.

**Functions:**

- [**inspect_claim**](inspect_claim.md) – Return one claim, and the requested categories about it.
- [**inspect_entity**](inspect_entity.md) – Return the identity of one entity, and the requested categories about it.
- [**inspect_relationship**](inspect_relationship.md) – Return one stated relation, and the requested categories about it.
- [**inventory_of**](inventory_of.md) – Return a complete inventory.
- [**is_record_id**](is_record_id.md) – Return whether a value is a UUID as the graph writes it.
- [**read_record**](read_record.md) – Find one record, then read each requested category by itself.

**Attributes:**

- [**MALFORMED**](MALFORMED.md) –
- [**NOT_VISIBLE**](NOT_VISIBLE.md) –
- [**Reader**](Reader.md) –
