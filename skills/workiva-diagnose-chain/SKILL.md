---
name: workiva-diagnose-chain
description: Use when a Workiva Chain run failed, stalled, or needs environment verification and a safe-rerun assessment before retrying. Skip for tie-out math, CSV schema checks, or XLSX import preflight.
---

# Diagnose a Failed Workiva Chain

Inspect Chain identity, environment binding, latest run metadata, workspace/connector gates, and operator handoff readiness in one deterministic call.

## Procedure

1. Confirm the authorized `chain_id` and `environment_id` (or pass caller `workspace_snapshot` and/or `operator_evidence`).
2. Call `diagnose_chain_failure` once with `chain_id`, `environment_id`, optional `workspace_snapshot`, and optional `operator_evidence`.
3. Report `verdict`, `latest_run`, `holds`, `operator_flags`, `rerun_gate`, and `unverified`.

## Decision Rules

- **Environment & workspace OAuth boundary:** Chain `environmentId` mismatch or mismatched `credential_workspace_id` vs `target_workspace_id` is an immediate `HOLD`.
- **Licensed vs enabled connectors & upload folders:** Account-level connector licenses do not prove workspace enablement (`connector_enabled=false` is `HOLD`); competing upload folders without `verified_upload_folder` trigger `HOLD`.
- **Withheld logs & side effects:** `safe_to_rerun_without_approval` is always `false`. When `raw_command_output_and_logs` is in `unverified`, direct the operator to native Chains logs before approving a rerun.
- **Operator cycle & rollforward gates:** Service tests, announced platform maintenance, or unconfirmed `Copy to Edit`/rollforward checkboxes never prove operator readiness (`HOLD`/`INCOMPLETE`); see the draft operator-handoff checklist.
