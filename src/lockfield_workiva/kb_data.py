"""Curated, strictly public Workiva API, Wdata, Chains, and reporting-trap knowledge base.

Every entry cites official public Workiva documentation. Contains zero private
credentials, client names, or internal infrastructure references.
"""

from __future__ import annotations

import re
from typing import Any

KB_ENTRIES: list[dict[str, Any]] = [
    {
        "id": "api-202-async-operations",
        "title": "202 Accepted is not completion — poll operations and verify by readback",
        "category": "platform-api",
        "tags": ["202", "async", "operation", "location", "poll", "write", "readback"],
        "summary": (
            "Workiva Platform write endpoints return HTTP 202 with a Location header pointing to "
            "/operations/{id}. Never treat 202 as applied: poll until terminal status (completed/failed/cancelled), "
            "never auto-retry a write once sent without checking state, and re-read destination cells/tables."
        ),
        "recovery": "Poll GET /operations/{operationId} with bounded backoff, then perform destination readback.",
        "official_url": "https://developers.workiva.com/platform-v1/platform-getoperationbyid/",
    },
    {
        "id": "api-pagination-next-link",
        "title": "Silent pagination truncation — follow @nextLink / cursor until exhausted",
        "category": "platform-api",
        "tags": ["pagination", "nextlink", "cursor", "truncation", "partial", "list"],
        "summary": (
            "Platform list endpoints return @nextLink and Wdata/Chains endpoints return cursor tokens. "
            "Stopping at page 1 silently drops sheets, sections, datasets, or chain runs and causes false READY verdicts. "
            "Always exhaust pages or explicitly flag `truncated: true` and return HOLD/INCOMPLETE."
        ),
        "recovery": "Follow @nextLink or cursor to null; if a safety page cap hits, mark checks_complete=false and refuse READY.",
        "official_url": "https://developers.workiva.com/platform-v1/platform-overview/",
    },
    {
        "id": "api-429-rate-limits",
        "title": "HTTP 429 rate limits — honor Retry-After across concurrent workers",
        "category": "platform-api",
        "tags": ["429", "rate-limit", "retry-after", "throttle", "backoff", "concurrency"],
        "summary": (
            "Workiva enforces per-workspace and per-identity rate limits. Uncoordinated retries amplify 429 storms. "
            "Honor the Retry-After header, cap concurrent reads (default <= 4), and never retry non-idempotent POST writes blindly."
        ),
        "recovery": "Sleep Retry-After seconds with jitter, reduce concurrency, and retry read-only GETs only.",
        "official_url": "https://developers.workiva.com/platform-v1/platform-overview/",
    },
    {
        "id": "wdata-refresh-destination-status",
        "title": "Connection refresh masking — check both sourceStatus and destinationStatus",
        "category": "wdata",
        "tags": ["wdata", "connection", "refresh", "status", "stale", "destinationStatus", "sourceStatus"],
        "summary": (
            "GET /s/wdata/prep/api/v1/connections/{id}/status returns separate sourceStatus and destinationStatus fields. "
            "A refresh where sourceStatus=COMPLETED and destinationStatus=RUNNING or ERROR is NOT complete—using lastRun or "
            "sourceStatus alone produces false READY verdicts on stale spreadsheets."
        ),
        "recovery": "Inspect both sourceStatus and destinationStatus for the exact jobId; treat any non-COMPLETED state as HOLD.",
        "official_url": "https://developers.workiva.com/wdata-v1/wdata-getconnectionstatus/",
    },
    {
        "id": "wdata-import-errors-and-csv-types",
        "title": "Wdata dataset import errors — screen CSV schema, types, and exact-text keys locally first",
        "category": "wdata",
        "tags": ["wdata", "csv", "dataset", "import", "error", "schema", "key", "leading-zero"],
        "summary": (
            "Wdata rejects or silently corrupts loads on duplicate headers, ragged row widths, unquoted decimals, "
            "non-ISO dates, or numeric-looking IDs whose leading zeros are coerced by float parsers. "
            "Always run exact-text CSV screening and check GET /s/wdata/prep/api/v1/file/{datasetId}/error."
        ),
        "recovery": "Run validate_data_load locally before upload; inspect dataset import errors on any partial load.",
        "official_url": "https://developers.workiva.com/wdata-v1/wdata-listfileerrors/",
    },
    {
        "id": "linked-table-empty-rest-read",
        "title": "Linked document tables can read empty/partial via REST — export decides visual truth",
        "category": "documents",
        "tags": ["document", "table", "linked", "empty", "rest", "export", "pdf", "publish"],
        "summary": (
            "A partial or empty REST cell read on a linked document table does not prove content was deleted, "
            "and unpublished source edits do not propagate to destination links until links are published. "
            "Verify visual and final-report state via document/section export and link publication timestamps."
        ),
        "recovery": "Check link publication status and verify final rendered content via PDF/DOCX export.",
        "official_url": "https://developers.workiva.com/platform-v1/platform-exportdocument/",
    },
    {
        "id": "spreadsheet-import-limits",
        "title": "Workiva Spreadsheet import limits — preflight XLSX before uploading",
        "category": "spreadsheets",
        "tags": ["xlsx", "import", "limits", "16mb", "3000000", "cells", "sheets", "rows", "columns", "characters"],
        "summary": (
            "Official Workiva spreadsheet ceilings: 16 MB file size, 1,000 sheets, 3,000,000 cells, "
            "1,048,576 rows, 16,384 columns, 100 characters per sheet name, and 32,767 characters per cell. "
            "Stale XML <dimension> tags can hide true cell counts; stream actual cell records before upload."
        ),
        "recovery": "Run preflight_workbook_import on the local XLSX before initiating a Workiva import.",
        "official_url": "https://support.workiva.com/hc/en-us/articles/9304473934612-Spreadsheet-feature-limits",
    },
    {
        "id": "numbers-stay-numbers-formatting",
        "title": "Numbers stay numbers — never write display strings, TEXT(), or pre-rounded values",
        "category": "spreadsheets",
        "tags": ["format", "number", "decimal", "rounding", "text", "formula", "tie-out"],
        "summary": (
            "Writing formatted display strings, TEXT() wrappers, or pre-rounded numbers breaks downstream links, "
            "rollforwards, and tie-outs. Keep full precision in numeric values, sum before rounding (HALF_UP), "
            "and apply presentation via Workiva value formats."
        ),
        "recovery": "Use check_report_readiness with explicit scales (units/thousands/millions) and exact Decimal arithmetic.",
        "official_url": "https://developers.workiva.com/platform-v1/platform-applyformats/",
    },
    {
        "id": "chains-history-envelope-and-rerun-gate",
        "title": "Chains run inspection — parse data.chainExecutors and gate reruns on side effects",
        "category": "chains",
        "tags": ["chains", "run", "failed", "history", "chainExecutors", "rerun", "environment"],
        "summary": (
            "Chains execution history returns a data.chainExecutors envelope with explicit cursor pagination. "
            "A failed run's summary metadata may not identify the first failing command when raw logs are withheld. "
            "Never rerun a Chain with side effects (exports, emails, ERP writes) without explicit operator confirmation."
        ),
        "recovery": "Use diagnose_chain_failure to verify chain/environment binding, inspect latest failure, and evaluate safe-rerun eligibility.",
        "official_url": "https://developers.workiva.com/chains-v1/chains-getchainrunhistory/",
    },
    {
        "id": "official-workiva-mcp-pairing",
        "title": "Pairing Lockfield with Workiva's official MCP and API Docs MCP",
        "category": "architecture",
        "tags": ["mcp", "official", "oauth", "chatgpt", "claude", "pairing"],
        "summary": (
            "Use Workiva's official Workiva MCP (user-permissioned OAuth) for live workspace access, "
            "Workiva's official API Documentation MCP for raw endpoint specs, and Lockfield's read-only checks "
            "for stale-value tracing, exact-decimal tie-outs, CSV/XLSX preflight, and READY/HOLD/INCOMPLETE verdicts."
        ),
        "recovery": "Keep public assistant connections read-only and credential-free via Lockfield's MCP server; use Workiva's official MCP or exported snapshots for live workspaces.",
        "official_url": "https://developers.workiva.com/",
    },
    {
        "id": "response-size-cap-and-csv-queries",
        "title": "2 MB response cap on Wdata query CSV downloads — bound queries server-side",
        "category": "wdata",
        "tags": ["query", "csv", "2mb", "response_too_large", "limit", "download"],
        "summary": (
            "Requesting a client-side row slice does not shrink the upstream Wdata CSV download. "
            "Stop reading past 2 MB and return response_too_large explicitly rather than truncating silently."
        ),
        "recovery": "Filter or aggregate in the Wdata query definition (WHERE / GROUP BY / fiscal period parameters) before downloading.",
        "official_url": "https://developers.workiva.com/wdata-v1/wdata-downloadqueryresult/",
    },
    {
        "id": "tied-totals-still-held",
        "title": "Why a report is HOLD even when face totals tie",
        "category": "reporting",
        "tags": ["hold", "ready", "tie-out", "stale", "unmapped", "residual", "unpublished", "blank", "dash"],
        "summary": (
            "Matching totals do NOT prove report readiness. A report must remain HOLD when any supporting source is stale, "
            "a connection refresh destination failed/is still running, a link edit is unpublished, a dataset has unresolved import errors, "
            "an account/department is unmapped with non-zero residual, or a supporting cell is blank, a dash, or an uncalculated formula."
        ),
        "recovery": "Run check_report_readiness to inspect math, lineage freshness, link publication, and mapping residuals together.",
        "official_url": "https://support.workiva.com/hc/en-us/sections/360006745611-Linking",
    },
    {
        "id": "rollforward-copy-archive-and-dialog-defaults",
        "title": "Rollforward Copy-to-Archive vs Copy-to-Edit and unchecked dialog defaults",
        "category": "reporting",
        "tags": ["rollforward", "copy", "archive", "edit", "connections", "defaults", "input-cells"],
        "summary": (
            "Use Copy to Archive rather than Copy to Edit for Wdata-bound workbooks unless an authoritative runbook proves connection direction. "
            "In Workiva copy/roll-forward dialogs, Collected values, Supporting notes, Input cell values, Comments, and Attachments default "
            "UNCHECKED while Tasks and Connections default CHECKED—unconfirmed defaults silently drop manual adjustments or break prior snapshots."
        ),
        "recovery": "Confirm Archive vs Edit procedure version and inspect every rollforward copy checkbox before running a period rollover.",
        "official_url": "https://support.workiva.com/hc/en-us/sections/360006745611-Linking",
    },
    {
        "id": "publishability-vs-math-tieout",
        "title": "Schedule tie-outs do not prove PDF publishability or independent review sign-off",
        "category": "reporting",
        "tags": ["publish", "pdf", "render", "highlight", "toc", "tie-out", "independent-review"],
        "summary": (
            "A report whose internal schedule math ties cleanly can still fail final publication due to PDF export errors, "
            "yellow highlight bleed, clickable print table-of-contents styling, comparative prior-period drift, static companion workbooks "
            "with zero formulas, or sole-builder self-review."
        ),
        "recovery": "Separate calculation tie-out from PDF render inspection, owner confirmation gates, and independent non-builder review.",
        "official_url": "https://developers.workiva.com/platform-v1/platform-exportdocument/",
    },
    {
        "id": "detail-vs-control-and-sign-unit-contracts",
        "title": "Separate non-additive control totals, check {+1,-1} signs, units, and wildcards",
        "category": "wdata",
        "tags": ["wdata", "sign", "units", "thousands", "wildcard", "control-total", "equilibrium", "rollforward", "blank"],
        "summary": (
            "Mixing subtotal/control or history-only rows into additive detail sums double-counts totals; grand total zero can mask "
            "per-entity imbalances; and literal '(blank)' strings, Excel wildcards (* ? ~), unvalidated sign multipliers outside {+1,-1}, "
            "or unscaled vs thousands mismatches corrupt rollups without raising CSV syntax errors."
        ),
        "recovery": "Pass intake_contract to validate_data_load to isolate control rows, verify per-group equilibrium and beg+net=end, and reject wildcards.",
        "official_url": "https://developers.workiva.com/wdata-v1/wdata-overview/",
    },
    {
        "id": "workspace-credential-and-connector-enablement",
        "title": "Workspace OAuth boundaries, licensed-vs-enabled connectors, and upload folder ambiguity",
        "category": "chains",
        "tags": ["workspace", "oauth", "credential", "connector", "sftp", "upload", "folder", "chain"],
        "summary": (
            "Purchasing premium connectors in a Workiva account does not enable them inside a workspace until an admin enables them; "
            "similarly, default org credentials must never execute against the wrong target workspace, and duplicate upload folders create silent drift."
        ),
        "recovery": "Verify workspace-scoped OAuth boundary, connector enabled state, and pinned upload folder via diagnose_chain_failure before running Chains.",
        "official_url": "https://developers.workiva.com/chains-v1/chains-overview/",
    },
    {
        "id": "operator-handoff-and-restore-proof",
        "title": "Operator handoff requires route exercise, recipient replay, and restore readback proof",
        "category": "architecture",
        "tags": ["handoff", "operator", "restore", "rollback", "replay", "route", "service-account"],
        "summary": (
            "Service-account runs, proposed architecture options, view-only recordings, or platform maintenance announcements do not prove "
            "that an organization's named preparer/operator can run a cycle, replay uploads/exports, or restore from an exact pre-change snapshot."
        ),
        "recovery": "Require named operator route exercise, destination upload + recipient replay, and pre-change snapshot + restore + downstream readback.",
        "official_url": "https://developers.workiva.com/",
    },
]

_TOKEN_RE = re.compile(r"[a-z0-9_.-]+")


def search_kb(query: str, *, category: str | None = None, limit: int = 5) -> dict[str, Any]:
    """Ranked deterministic keyword search over the public Workiva KB."""
    q = (query or "").strip()
    if not q:
        raise ValueError("query must be a non-empty string.")
    if not 1 <= limit <= 12:
        raise ValueError("limit must be between 1 and 12.")
    q_tokens = set(_TOKEN_RE.findall(q.lower()))
    scored: list[tuple[int, dict[str, Any]]] = []
    for entry in KB_ENTRIES:
        if category and entry["category"] != category:
            continue
        score = 0
        title_l = entry["title"].lower()
        summary_l = entry["summary"].lower()
        tags = {t.lower() for t in entry["tags"]}
        if q.lower() in title_l:
            score += 10
        if q.lower() in summary_l:
            score += 5
        for tok in q_tokens:
            if tok in tags:
                score += 6
            if tok in title_l:
                score += 4
            if tok in summary_l:
                score += 2
        if score > 0:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    matches = [
        {
            "id": e["id"],
            "score": s,
            "category": e["category"],
            "title": e["title"],
            "summary": e["summary"],
            "recovery": e["recovery"],
            "official_url": e["official_url"],
        }
        for s, e in scored[:limit]
    ]
    return {
        "query": q,
        "category_filter": category,
        "total_kb_entries": len(KB_ENTRIES),
        "match_count": len(matches),
        "matches": matches,
        "official_docs_root": "https://developers.workiva.com/",
    }
