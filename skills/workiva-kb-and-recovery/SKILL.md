---
name: workiva-kb-and-recovery
description: Use when looking up official Workiva API rules, handling HTTP 202 async operations, HTTP 429 rate limits, @nextLink/cursor pagination, 2 MB Wdata CSV caps, linked-table empty REST reads, or pairing Lockfield with Workiva's official MCP. Skip when running a concrete tie-out, CSV check, or XLSX preflight.
---

# Workiva API Knowledge Base & Failure Recovery

Retrieve source-cited official Workiva platform rules and deterministic recovery steps in one local call instead of guessing or burning web searches.

## Procedure

1. Call `search_workiva_kb` once with a concise `query` (e.g., `"202 async readback"`, `"429 retry-after"`, `"rollforward copy defaults"`, `"publishability pdf tie-out"`, `"connector enabled workspace"`, `"operator restore readback"`) and optional `category`.
2. Follow the returned `recovery` steps and cite `official_url` when explaining platform constraints to operators.
3. For raw endpoint schemas not covered by the deterministic trap catalog, query Workiva's official API Documentation MCP.

## Decision Rules

- **202 & pagination:** Poll `/operations/{id}` to terminal completion with destination readback, exhaust `@nextLink`/cursor tokens before trusting empty sets, and honor `Retry-After` on GETs.
- **Rollforward & publishability boundaries:** Copy data-bound workbooks via Copy to Archive with explicit confirmation of default-unchecked copy options, and never equate internal schedule tie-outs with PDF publishability or independent review.
- **Official MCP & credential isolation:** Pair Lockfield stateless tools with Workiva's official MCP per workspace OAuth boundary; confirm connectors are workspace-enabled (not merely licensed).
