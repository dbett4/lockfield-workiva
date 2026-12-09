---
name: workiva-report-readiness
description: Use when checking financial statement tie-outs, balance rollforwards, cross-sheet scale reconciliations, or explaining why a Workiva report is HOLD even though face totals tie. Skip for raw Chain failures or XLSX file-size preflight.
---

# Check Workiva Report Readiness

Verify exact-decimal math, lineage, publishability, control coverage, and review-separation gates together in one call so tying totals never mask a held report.

## Procedure

1. Collect explicit `tie_outs` (`reported`, `supporting`, `scale`, `sign`, `tolerance`), `lineage_checks`, `mapping_residuals`, `document_tables`, truncation/202 flags, plus optional `verdict_scope`, `required_dimensions`, `required_checks`/`check_results`, `documented_exceptions`, `render_checks`, `operator_checks`, and `control_checks`.
2. Call `check_report_readiness` once.
3. Report `verdict`, `verdict_scope`, `report_ready`, `totals_tie`, `check_statuses`, `owner_approval_verified`, every `holds` item, and all `unverified` items.

## Decision Rules

- **Math tie-out is not report readiness:** Ties alone use `verdict_scope="math_only"` (`report_ready: false`); full `report_readiness` requires completed lineage (`{}` lineage is `INCOMPLETE`), non-empty controls, render verification, and owner approvals on documented exceptions.
- **Control & render traps:** Duplicate or unformula'd literal `PASS` checks, `0`-row controls, cached `0` vs non-zero detail totals, truncated `>750` unmatched queues, PDF export/highlight/print-TOC defects, sole-builder self-review, or pending owner confirmations force `HOLD`/`INCOMPLETE`.
- **No guessed zeros:** Blanks, dashes, `#REF!`, malformed commas, and uncalculated formulas stay `not_evaluated` and trigger `HOLD`.
