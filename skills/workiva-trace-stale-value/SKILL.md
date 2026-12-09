---
name: workiva-trace-stale-value
description: Use when a Workiva spreadsheet cell, linked report figure, or document table shows a stale, outdated, or unexpected number and you need to trace lineage across links, Wdata connections, queries, datasets, and Chains. Skip for CSV upload screening or workbook size limits.
---

# Trace a stale Workiva figure

A report figure hasn't changed after a refresh, or it shows a number from the wrong period.

1. Identify the spreadsheet, sheet, cell, and expected period. Get the report link, connection, Wdata query, dataset, and upstream Chain evidence through Workiva's official MCP or a supplied workspace snapshot.
2. Run `trace_stale_value` with `spreadsheet_id`, `sheet_id`, `cell`, and `workspace_snapshot`. Use `expected_contract` for `expected_period`, `period_required`, `expected_binding` and `observed_binding`, or `key_cardinality` when you have that evidence.
3. Tell the reviewer where the figure stopped updating. List each confirmed cause, missing query table, and unverified item. State whether the root cause is verified. Use **READY** for a trace that passed, **HOLD** for a problem the evidence shows, and **INCOMPLETE** when further evidence is needed.

Check both ends of the refresh. A completed source with an unfinished or failed destination, an unpublished link, or truncated pagination puts the trace on HOLD. A declared query table missing from the snapshot prevents READY. Check the reporting period, duplicate or partial keys, and the report's actual object, range, and revision even when the amounts match. An equal amount can belong to a different line. Get explicit operator confirmation before any connection refresh or Chain rerun.
