---
name: workiva-diagnose-chain
description: Use when a Workiva Chain run failed, stalled, or needs environment verification and a safe-rerun assessment before retrying. Skip for tie-out math, CSV schema checks, or XLSX import preflight.
---

# Diagnose a failed Workiva Chain

A Chain failed or stalled, and the operator needs to know what to fix before retrying.

1. Confirm the Chain ID and environment ID. Gather the latest run, workspace settings, and any operator handoff, restore, or rollforward evidence you have.
2. Run `diagnose_chain_failure` with `chain_id` and `environment_id`. Include `workspace_snapshot` for the run evidence and `operator_evidence` for the checks the operator has completed.
3. Tell the operator which step failed, which environment it ran in, and what to check before retrying. **READY** means the checks in scope passed. **HOLD** means a problem needs attention. **INCOMPLETE** means more evidence is needed. State any unresolved operator checks and get approval for every rerun. If raw logs are missing, point the operator to the native Chains run history.

Put the run on HOLD if the Chain's environment or the credential's workspace differs from the intended target. Verify that the connector is enabled in that workspace and confirm the upload folder when more than one is possible. Check that the recipient can run the procedure and verify the restored data. Service tests, an announced maintenance, or unchecked Copy to Edit and rollforward options leave operator readiness unverified. Review the effect of retrying each failed step before approving a rerun.
