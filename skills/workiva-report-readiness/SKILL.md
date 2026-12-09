---
name: workiva-report-readiness
description: Use when checking financial statement tie-outs, balance rollforwards, cross-sheet scale reconciliations, or explaining why a Workiva report is HOLD even though face totals tie. Skip for raw Chain failures or XLSX file-size preflight.
---

# Check whether a Workiva report is ready

The reported figures may tie to the schedules, and a reviewer still needs to know whether the report can proceed.

1. Gather reported amounts and supporting schedules, with units, signs, and tolerances. Collect source and link checks, unmapped amounts, document table and export evidence, truncated-read flags, and pending operations. Include the review scope, required dimensions and check IDs, check results, approved exceptions, and evidence for controls, rendering, and operator review.
2. Run `check_report_readiness`. Use `verdict_scope="math_only"` for tie-outs alone and `verdict_scope="report_readiness"` for a release-readiness decision. Full readiness requires verified source links, non-empty controls, verified report output, and owner approvals for documented exceptions.
3. Tell the reviewer which figures tie and what the scope covers. Include every blocker and missing item, the status of required checks, and whether owner approval was verified. **READY** means the checks in scope passed. **HOLD** means a known issue blocks the next step. **INCOMPLETE** means the reviewer still needs evidence.

Treat blanks, dashes, `#REF!`, malformed commas, and uncalculated formulas as amounts the tool cannot evaluate. Investigate duplicate checks, hardcoded PASS results, controls with zero rows, cached zeros that disagree with detail, and unmatched-item lists truncated above 750 rows. Check PDF export, highlighting, and the printed table of contents. An empty source check, builder-only review, or pending owner confirmation leaves review evidence open. Report the tie-out separately from the decision to release.
