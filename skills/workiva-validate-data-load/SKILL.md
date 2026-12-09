---
name: workiva-validate-data-load
description: Use when screening a CSV file against a Wdata table schema, checking duplicate or missing keys, verifying exact-decimal column totals, checking account/department mapping residuals, or reviewing Wdata dataset import errors before uploading. Skip for XLSX workbook size limits or Chain failures.
---

# Validate a Workiva Wdata Data Load

Run one deterministic pre-upload screen so schema mismatches, leading-zero coercions, duplicate keys, unit/sign errors, and unmapped residuals fail before touching Wdata.

## Procedure

1. Obtain the explicit Wdata table schema (`columns`) and bounded CSV text. Never guess column types or fiscal mappings from headers.
2. Call `validate_data_load` once with `csv_text`, `columns`, optional `key_columns`, `mapping` + `mapping_column` + `amount_column`, and optional `intake_contract`.
3. Report `verdict` (`READY`, `HOLD`, or `INCOMPLETE`), `issues`, `numeric_totals`, `role_summary`, `mapping_summary.unmapped_residual_amount`, and `dataset_import_errors`.

## Decision Rules

- **Exact-text keys & types:** Leading zeros, date-ambiguous strings (e.g. range labels), and text vs integer columns (`incoming_types`) must match strictly; reject Excel wildcards (`*`, `?`, `~`) and literal `"(blank)"` key sentinels.
- **Units, signs & load modes:** Validate explicit units (`units` vs `thousands`), `{+1, -1}` sign multipliers, `append` key overlap/scope completeness, and `replace` dataset/revision targets before loading.
- **Detail vs control & blank semantics:** Exclude `control_total` and non-input `history` rows from additive detail sums; check per-group equilibrium and `beginning + net_change = ending`; never coerce unapproved blank amounts to zero or auto-plug residuals without `tolerance_approval_ref`.
- **Local scope boundary:** `READY` sets `native_import_verified: false` and never uploads data or grants accounting sign-off.
