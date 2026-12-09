---
name: workiva-trace-stale-value
description: Use when a Workiva spreadsheet cell, linked report figure, or document table shows a stale, outdated, or unexpected number and you need to trace lineage across links, Wdata connections, queries, datasets, and Chains. Skip for CSV upload screening or workbook size limits.
---

# Trace a Stale Workiva Value

Diagnose why a linked Workiva number is stale in one compound tool call instead of chaining manual endpoint reads.

## Procedure

1. Gather the cell/connection/query/dataset snapshot via Workiva's official MCP (user-permissioned OAuth) or caller-supplied JSON snapshot.
2. Call `trace_stale_value` once with `spreadsheet_id`, `sheet_id`, `cell`, optional `workspace_snapshot`, and optional `expected_contract` (`expected_period`, `period_required`, `expected_binding`/`observed_binding`, `key_cardinality`).
3. Report the returned `verdict` (`READY`, `HOLD`, or `INCOMPLETE`), `root_cause_verified`, `missing_dependencies`, every `root_causes` entry, and every `unverified` item.

## Decision Rules

- **Missing dependencies:** Declared query tables absent from `wdata_tables` always populate `missing_dependencies` and prevent `READY` (`INCOMPLETE` or `HOLD`).
- **Period & consumer binding:** Supply `expected_contract`; period mismatches, partial key ambiguity, equal-amount label ambiguity, or mismatched consumer object/range/revision bindings trigger `HOLD` even when displayed amounts match.
- **Refresh masking & unpublished links:** `sourceStatus=COMPLETED` with non-`COMPLETED` `destinationStatus`, `linkPublished=false`, or `pagination_truncated` is always `HOLD`.
- **No silent refreshes:** Never trigger a connection refresh or Chain rerun from this skill without explicit operator confirmation.
