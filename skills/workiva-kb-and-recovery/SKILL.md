---
name: workiva-kb-and-recovery
description: Use when looking up official Workiva API rules, handling HTTP 202 async operations, HTTP 429 rate limits, @nextLink/cursor pagination, 2 MB Wdata CSV caps, linked-table empty REST reads, or pairing Lockfield with Workiva's official MCP. Skip when running a concrete tie-out, CSV check, or XLSX preflight.
---

# Find Workiva rules and recovery steps

A Workiva request returned a confusing status, stopped mid-download, or produced evidence you can't trust for review.

1. Run `search_workiva_kb` with the error and the action you tried. Use focused searches such as `202 completion readback`, `429 retry-after`, `rollforward copy defaults`, or `linked table empty export`. Add `category` when the product area is known.
2. Use the matching recovery steps and link to the official Workiva page in `official_url`. For endpoint fields or request syntax, check Workiva's official API Documentation MCP. Use authorized Workiva access for live workspace evidence, and confirm that the connector is enabled in that workspace.
3. Tell the reviewer what the rule requires, what you verified, and what to check next. A help search returns guidance. When a separate Lockfield check gives a verdict, report **READY** as checks passed within scope, **HOLD** as a confirmed blocker, and **INCOMPLETE** as evidence still needed.

For an HTTP 202 response, poll `/operations/{id}` until the operation ends and confirm the result at the destination. Follow every `@nextLink` or cursor before relying on counts or empty results. Honor `Retry-After` on GETs and narrow Wdata CSV queries that hit the 2 MB download cap. If a linked table reads as empty, check the export before deciding that the table is empty.

For a rollforward archive, use Copy to Archive for data-bound workbooks and confirm the options that start unchecked. Verify the PDF and independent review separately from the schedule tie-outs.
