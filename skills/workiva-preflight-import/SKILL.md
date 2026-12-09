---
name: workiva-preflight-import
description: Use before importing an Excel (.xlsx) workbook into Workiva Spreadsheets to verify file size, sheet count, actual cell record count, row/column ceilings, sheet-name length, cell character limits, and XML safety. Skip for CSV Wdata loads or live tie-outs.
---

# Check an Excel workbook before Workiva import

You need to know whether an Excel workbook fits Workiva Spreadsheets' import limits and whether the file opens cleanly.

1. Get the exact `.xlsx` file you plan to import. Confirm whether you expect live formulas, merged cells, or data validation rules.
2. Run `preflight_workbook_import` with `file_path` in the local CLI or MCP, or with `xlsx_base64` on the hosted server. Use `use_demo_sample: true` to try the check on a sample. If the hosted scan reaches its cell limit, run the local CLI against the original file.
3. Name each affected sheet or cell, the blocker, and the fix. Include actual cell counts, sheet extents, formula counts, merged ranges, data validation rules, and warnings that matter. **READY** means the package and capacity checks passed. **HOLD** means a limit or file check failed. **INCOMPLETE** means the scan needs more evidence or a local run.

Workiva's limits are 16 MB, 1,000 sheets, 3,000,000 cells, 1,048,576 rows, 16,384 columns, 100 characters per sheet name, and 32,767 characters per cell. Unexpected XML document or external entity declarations, duplicate ZIP entries, failed CRC-32 integrity checks, rows out of order, or duplicate cell addresses put the file on HOLD.

Check date serials, text conversion, formula compatibility, and formatting after import. If the workbook should calculate live but has zero formulas, verify the calculations in Workiva or use `check_report_readiness` with supporting figures. Cached totals and typed PASS labels leave calculations unverified.
