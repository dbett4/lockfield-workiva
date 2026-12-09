---
name: workiva-validate-data-load
description: Use when screening a CSV file against a Wdata table schema, checking duplicate or missing keys, verifying exact-decimal column totals, checking account/department mapping residuals, or reviewing Wdata dataset import errors before uploading. Skip for XLSX workbook size limits or Chain failures.
---

# Check a CSV before loading it into Wdata

A CSV is ready to send to Wdata, and you need to catch rejected rows or differences in the amounts before upload.

1. Get the CSV and the target table's column definitions. Confirm the intended period, entity, column types, keys, mappings, units, signs, and load mode with the data owner.
2. Run `validate_data_load` with `csv_text` and `columns`. Supply `key_columns` and, when applicable, `mapping`, `mapping_column`, and `amount_column`. Add `table_id` and the workspace snapshot to review dataset errors. Use `intake_contract` for the period, types, load mode, and other confirmed rules.
3. Give the reviewer the affected rows and columns, detail totals, totals by row role, unmapped amount, and dataset import errors. **READY** means the pre-upload checks passed. **HOLD** means a problem needs correction. **INCOMPLETE** means the file or table evidence is insufficient. Confirm the actual import separately in Workiva.

Keep text keys exact, including leading zeros and date-like labels. Check incoming text versus numeric types, Excel wildcard characters (`*`, `?`, `~`), and literal `(blank)` keys. Check the stated units and sign multipliers of +1 or -1. For append, check key overlap and whether the input covers the intended scope. For replace, confirm the dataset and revision.

Keep control totals and non-input history out of detail sums. Check each group's balance and confirm that beginning balance plus net change equals ending balance. Treat blank amounts as unknown unless the owner has approved zero. Keep unmapped differences visible and apply a tolerance only with its approval reference.
