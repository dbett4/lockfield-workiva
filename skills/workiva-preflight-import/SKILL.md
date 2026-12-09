---
name: workiva-preflight-import
description: Use before importing an Excel (.xlsx) workbook into Workiva Spreadsheets to verify file size, sheet count, actual cell record count, row/column ceilings, sheet-name length, cell character limits, and XML safety. Skip for CSV Wdata loads or live tie-outs.
---

# Preflight a Workiva XLSX Import

Stream-inspect an `.xlsx` package locally before uploading to catch hard Workiva import limits and malformed XML in seconds.

## Procedure

1. Call `preflight_workbook_import` once with `file_path` (local CLI/MCP), `xlsx_base64` (stateless Worker MCP), or `use_demo_sample: true`.
2. Inspect `verdict` (`READY` or `HOLD`), `blockers`, `warnings`, and per-sheet counts (`cell_records`, `rectangular_extent`, `formulas`, `merged_ranges`, `data_validations`).

## Decision Rules

- **Official ceilings enforced:** 16 MB file size, 1,000 sheets, 3,000,000 cells, 1,048,576 rows, 16,384 columns, 100-char sheet names, and 32,767-char cells.
- **Zero-formula & static cache awareness:** When `formula_count` is `0` on a workbook expected to run dynamic tie-out or control gates, treat cached totals/literal `PASS` strings as unverified until paired with `check_report_readiness` or live formula verification.
- **Security & structure:** Any DTD/XXE declaration, duplicate ZIP entry, CRC-32 mismatch, non-monotonic rows, or duplicate cell address triggers `HOLD` (`package_unverified`).
- **Scope boundary:** `READY` certifies package and capacity limits only; date-serial/text coercion, formula compatibility, and visual layout still require verification after import.
