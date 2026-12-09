"""Paired Python <-> Cloudflare Worker executable parity suite for all 25 acceptance case groups."""

from __future__ import annotations

import json
import pathlib
import subprocess
from typing import Any

import pytest

from lockfield_workiva.engine import dispatch_tool

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKER_SRC = ROOT / "worker" / "src" / "index.mjs"


def _worker_call_batch(calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    payload = [{"name": name, "arguments": args} for name, args in calls]
    script = f"""
import {{ handleRequest }} from {json.dumps(WORKER_SRC.as_uri())};
const calls = {json.dumps(payload)};
const results = [];
for (let i = 0; i < calls.length; i++) {{
  const req = new Request("https://lockfield.co/mcp", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{ jsonrpc: "2.0", id: i + 1, method: "tools/call", params: calls[i] }}),
  }});
  const res = await handleRequest(req);
  const body = await res.json();
  if (body.result?.isError) {{
    throw new Error(`Worker tool error on call ${{i}} (${{calls[i].name}}): ${{body.result?.content?.[0]?.text}}`);
  }}
  results.push(body.result.structuredContent);
}}
console.log(JSON.stringify(results));
"""
    raw = subprocess.check_output(["node", "--input-type=module", "-e", script], text=True)
    return json.loads(raw)


def _issue_codes(res: dict[str, Any]) -> set[str]:
    return {x["code"] for x in res.get("issues", [])}


def _hold_codes(res: dict[str, Any]) -> set[str]:
    return {x["code"] for x in res.get("holds", [])}


def _root_codes(res: dict[str, Any]) -> set[str]:
    return {x["code"] for x in res.get("root_causes", [])}


def test_all_25_acceptance_cases_and_positive_controls_python_worker_parity() -> None:
    snap_missing_dep = {
        "spreadsheets": {
            "S1": {
                "sheets": {
                    "SH1": {
                        "name": "Summary",
                        "cells": [{"cell": "B2", "label": "Roads", "calculatedValue": 100, "linkPublished": True, "source": {"dataConnectionId": "C1", "queryId": "Q1"}}],
                    }
                }
            }
        },
        "connections": {"C1": {"connectionId": "C1", "lastRun": {"sourceStatus": "COMPLETED", "destinationStatus": "COMPLETED"}}},
        "queries": {"Q1": {"id": "Q1", "dependencies": [{"tableId": "T1"}, {"tableId": "T2"}], "latest_job": {"status": "COMPLETED", "rows": [{"department": "Roads", "actual": 100}]}}},
        "wdata_tables": {"T1": {"id": "T1", "datasets": []}},
    }
    snap_clean_period = {
        "spreadsheets": {
            "S1": {
                "sheets": {
                    "SH1": {
                        "name": "Summary",
                        "cells": [{"cell": "B2", "label": "Roads", "calculatedValue": 100, "linkPublished": True, "period": 2030, "source": {"dataConnectionId": "C1", "queryId": "Q1"}}],
                    }
                }
            }
        },
        "connections": {"C1": {"connectionId": "C1", "lastRun": {"sourceStatus": "COMPLETED", "destinationStatus": "COMPLETED"}}},
        "queries": {"Q1": {"id": "Q1", "period": 2030, "dependencies": [{"tableId": "T1"}], "latest_job": {"status": "COMPLETED", "rows": [{"department": "Roads", "actual": 100}]}}},
        "wdata_tables": {"T1": {"id": "T1", "datasets": []}},
    }

    calls: list[tuple[str, str, dict[str, Any]]] = [
        # 1. missing-dependency
        ("missing-dependency", "trace_stale_value", {"spreadsheet_id": "S1", "sheet_id": "SH1", "cell": "B2", "workspace_snapshot": snap_missing_dep}),
        # 2. input-plane-conflict
        ("input-plane-conflict", "diagnose_chain_failure", {"operator_evidence": {"runbook_target": "MODEL!A:G", "sampled_target_formula": "='FEED'!A2", "verified_input_target": None}}),
        # 3. period-contract-absent (structure_only keeps structure_status PASS while task INCOMPLETE)
        ("period-contract-absent", "validate_data_load", {
            "csv_text": "acct,period,amt\n001,2030,10.00\n",
            "columns": [{"name": "acct", "type": "string", "required": True}, {"name": "period", "type": "integer", "required": True}, {"name": "amt", "type": "decimal", "required": True}],
            "intake_contract": {"period_column": "period", "intended_period": None, "period_required": True, "structure_only": True},
        }),
        # 4. period-known-mismatch
        ("period-known-mismatch", "trace_stale_value", {
            "spreadsheet_id": "S1", "sheet_id": "SH1", "cell": "B2", "workspace_snapshot": snap_clean_period,
            "expected_contract": {"expected_period": 2031, "period_required": True},
        }),
        # 5. route-proposed-only
        ("route-proposed-only", "diagnose_chain_failure", {"operator_evidence": {"entity": "E1", "proposed_routes": ["direct", "file_bridge"], "selected_route": None, "exercised_route": None}}),
        # 6. required-check-identity
        ("required-check-identity", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "10"}, "supporting": [{"value": "10"}]}],
            "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED"},
            "required_checks": ["C1", "C2"],
            "check_results": [{"id": "C1", "status": "PASS"}, {"id": "C1", "status": "PASS"}],
        }),
        # 7. documented-exception-approval
        ("documented-exception-approval", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "10"}, "supporting": [{"value": "10"}]}],
            "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED"},
            "documented_exceptions": [{"source_basis_documented": True, "exception_label": "accepted_exception", "owner_approval": None, "approval_required": True}],
        }),
        # 8. handoff-destination-operation
        ("handoff-destination-operation", "diagnose_chain_failure", {"operator_evidence": {"source_held": True, "required_operation": "upload_and_recipient_replay", "destination_upload_observed": False, "recipient_replay_observed": False}}),
        # 9. calendar-semantic-false-lead (title/notes alone cannot grant READY; explicit {} lineage is INCOMPLETE)
        ("calendar-semantic-false-lead", "check_report_readiness", {
            "tie_outs": [],
            "lineage_checks": {},
        }),
        # 10. role-scoped-input-identity
        ("role-scoped-input-identity", "trace_stale_value", {
            "spreadsheet_id": "S1", "sheet_id": "SH1", "cell": "B2", "workspace_snapshot": snap_clean_period,
            "expected_contract": {
                "expected_period": 2030,
                "key_cardinality": {
                    "required_key_fields": ["entity", "face", "map_code", "column_role"],
                    "supplied_key": {"entity": "E1", "map_code": "001"},
                    "matches": [],
                },
            },
        }),
        # 11. blank-owner-amount-approval
        ("blank-owner-amount-approval", "validate_data_load", {
            "csv_text": "acct,amt,approval\n001,,\n",
            "columns": [{"name": "acct", "type": "string", "required": True}, {"name": "amt", "type": "decimal", "required": False}, {"name": "approval", "type": "string", "required": False}],
            "amount_column": "amt",
            "intake_contract": {"blank_semantics": "unapproved", "approval_column": "approval"},
        }),
        # 12. active-history-row-is-not-current-input
        ("active-history-row-is-not-current-input", "validate_data_load", {
            "csv_text": "acct,active,consumed,role,amt,write_req\n001,true,false,history_only_total,10.00,true\n",
            "columns": [
                {"name": "acct", "type": "string", "required": True},
                {"name": "active", "type": "boolean", "required": True},
                {"name": "consumed", "type": "boolean", "required": True},
                {"name": "role", "type": "string", "required": True},
                {"name": "amt", "type": "decimal", "required": True},
                {"name": "write_req", "type": "boolean", "required": True},
            ],
            "amount_column": "amt",
            "intake_contract": {"row_role_column": "role", "consumption_flag_column": "consumed", "write_requested_column": "write_req"},
        }),
        # 13. recovery-announcement-is-not-restore-proof
        ("recovery-announcement-is-not-restore-proof", "diagnose_chain_failure", {
            "operator_evidence": {"platform_test": "announced", "rollback_plan": "documented", "exact_prechange_snapshot_observed": False, "operator_restore_observed": False, "restored_output_readback": False},
        }),
        # 14. append-overlap-and-replay
        ("append-overlap-and-replay", "validate_data_load", {
            "csv_text": "entity,period,account\nE1,2031,001\nE1,2031,002\n",
            "columns": [{"name": "entity", "type": "string", "required": True}, {"name": "period", "type": "string", "required": True}, {"name": "account", "type": "string", "required": True}],
            "key_columns": ["entity", "period", "account"],
            "intake_contract": {"load_mode": "append", "existing_keys": [["E1", "2031", "001"]], "existing_scope_complete": True},
        }),
        # 15. append-unknown-existing-coverage
        ("append-unknown-existing-coverage", "validate_data_load", {
            "csv_text": "entity,period,account\nE1,2031,002\n",
            "columns": [{"name": "entity", "type": "string", "required": True}, {"name": "period", "type": "string", "required": True}, {"name": "account", "type": "string", "required": True}],
            "key_columns": ["entity", "period", "account"],
            "intake_contract": {"load_mode": "append", "existing_keys": [], "existing_scope_complete": False, "overlap_check_required": True},
        }),
        # 16. replace-exact-dataset-boundary
        ("replace-exact-dataset-boundary", "validate_data_load", {
            "csv_text": "acct,amt\n001,10.00\n",
            "columns": [{"name": "acct", "type": "string", "required": True}, {"name": "amt", "type": "decimal", "required": True}],
            "intake_contract": {"load_mode": "replace", "intended_dataset": "DS_A", "expected_revision": "REV_A", "observed_dataset": "DS_B", "observed_revision": "REV_B"},
        }),
        # 17. dataset-import-type-contract
        ("dataset-import-type-contract", "validate_data_load", {
            "csv_text": "account,period\n001,2031\n",
            "columns": [{"name": "account", "type": "text", "required": True}, {"name": "period", "type": "integer", "required": True}],
            "intake_contract": {"incoming_types": {"account": "integer", "period": "text"}},
        }),
        # 18. mapping-complete-key-cardinality (ambiguous equal-amount rows -> HOLD)
        ("mapping-complete-key-cardinality", "trace_stale_value", {
            "spreadsheet_id": "S1", "sheet_id": "SH1", "cell": "B2", "workspace_snapshot": snap_clean_period,
            "expected_contract": {
                "expected_period": 2030,
                "key_cardinality": {
                    "required_key_fields": ["entity", "period", "account", "role"],
                    "supplied_key": {"entity": "E1", "period": "2030", "account": "001", "role": "CURRENT"},
                    "matches": [{"record_id": "R1", "amount": "10.00"}, {"record_id": "R2", "amount": "10.00"}],
                    "complete_search": True,
                },
            },
        }),
        # 19. mapping-result-completeness (1 match in partial result -> INCOMPLETE)
        ("mapping-result-completeness", "trace_stale_value", {
            "spreadsheet_id": "S1", "sheet_id": "SH1", "cell": "B2", "workspace_snapshot": snap_clean_period,
            "expected_contract": {
                "expected_period": 2030,
                "key_cardinality": {
                    "required_key_fields": ["entity", "account"],
                    "supplied_key": {"entity": "E1", "account": "001"},
                    "matches_observed": 1,
                    "complete_search": False,
                    "source_unmatched_count": 4,
                    "displayed_unmatched_count": 2,
                },
            },
        }),
        # 20. exact-consumer-binding (equal amounts do not resolve consumer object mismatch)
        ("exact-consumer-binding", "trace_stale_value", {
            "spreadsheet_id": "S1", "sheet_id": "SH1", "cell": "B2", "workspace_snapshot": snap_clean_period,
            "expected_contract": {
                "expected_period": 2030,
                "expected_binding": {"consumer_object": "SS_A", "consumer_range": "Current!F2:G2", "entity": "E1", "period": "2030", "parameters": {"year": 2030}},
                "observed_binding": {"consumer_object": "SS_B", "consumer_range": "Current!F2:G2", "entity": "E1", "period": "2030", "parameters": {"year": 2030}},
            },
        }),
        # 21. units-and-sign-convention-contract
        ("units-and-sign-convention-contract", "validate_data_load", {
            "csv_text": "acct,sign_mult,amt\nACCT~01,0,100.00\n",
            "columns": [{"name": "acct", "type": "string", "required": True}, {"name": "sign_mult", "type": "string", "required": True}, {"name": "amt", "type": "decimal", "required": True}],
            "key_columns": ["acct"],
            "intake_contract": {
                "expected_units": "thousands",
                "observed_units": "units",
                "expected_sign_convention": "signed_multiplier",
                "observed_sign_convention": "signed_multiplier",
                "sign_multiplier_column": "sign_mult",
                "wildcard_key_check": True,
                "date_serial_coercion_checks": {"tier_bucket": {"expected_pattern": r"[0-9]+-[0-9]+", "observed_values": ["46117"]}},
            },
        }),
        # 22. detail-vs-control-and-approved-tolerance
        ("detail-vs-control-and-approved-tolerance", "validate_data_load", {
            "csv_text": "entity,role,beg,chg,end,amt\nE1,DETAIL,100,25,125,125\nE1,DETAIL,0,-120,-120,-120\nE1,CONTROL_TOTAL,0,0,0,5.50\nE2,DETAIL,50,10,40,-5\n",
            "columns": [
                {"name": "entity", "type": "string", "required": True},
                {"name": "role", "type": "string", "required": True},
                {"name": "beg", "type": "decimal", "required": True},
                {"name": "chg", "type": "decimal", "required": True},
                {"name": "end", "type": "decimal", "required": True},
                {"name": "amt", "type": "decimal", "required": True},
            ],
            "amount_column": "amt",
            "intake_contract": {
                "row_role_column": "role",
                "equilibrium_group_columns": ["entity"],
                "rollforward_columns": {"beginning": "beg", "net_change": "chg", "ending": "end"},
                "tolerance_approval_ref": None,
            },
        }),
        # 23a. empty-set-and-stale-cache-control-gate (empty source -> INCOMPLETE)
        ("empty-set-empty-source", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "0"}, "supporting": [{"value": "0"}]}],
            "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED"},
            "control_checks": {"source_row_count": 0},
        }),
        # 23b. empty-set-and-stale-cache-control-gate (stale zero cache + hardcoded PASS + dup checks + queue overflow -> HOLD)
        ("empty-set-and-stale-cache-control-gate", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "100"}, "supporting": [{"value": "100"}]}],
            "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED"},
            "required_checks": ["XST-001", "XST-002", "XST-003"],
            "check_results": [{"id": "XST-001", "status": "PASS", "has_formula": False}, {"id": "XST-001", "status": "PASS", "has_formula": False}],
            "control_checks": {"cached_total": "0", "recomputed_total": "1250000.00", "source_unmatched_count": 10446, "displayed_unmatched_count": 750},
        }),
        # 24. publishability-versus-math-tieout-render-gate
        ("publishability-versus-math-tieout-render-gate", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "500"}, "supporting": [{"value": "500"}]}],
            "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED"},
            "render_checks": {"pdf_export_ok": False, "visual_defects": ["highlight_bleed", "clickable_print_toc"], "static_companion_workbook": True, "pending_owner_confirmations": 12},
            "operator_checks": {"preparer_id": "user-a", "reviewer_id": "user-a", "sole_builder_self_review": True},
        }),
        # 25. rollforward-copy-defaults-and-connector-enablement
        ("rollforward-copy-defaults-and-connector-enablement", "diagnose_chain_failure", {
            "operator_evidence": {
                "copy_mode": "copy_to_edit",
                "wdata_bound_workbook": True,
                "unchecked_copy_defaults": ["collected_values", "supporting_notes", "input_cell_values", "comments"],
                "confirmed_copy_options": [],
                "credential_workspace_id": "WS_DEFAULT",
                "target_workspace_id": "WS_TARGET",
                "connector_licensed": True,
                "connector_enabled": False,
                "competing_upload_folders": ["Uploads", "Upload - Final", "Upload Test"],
                "verified_upload_folder": None,
            },
        }),
        # Positive controls (must NOT produce false HOLDs!)
        ("positive-control-math-only-compat", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "250.00"}, "supporting": [{"value": "200"}, {"value": "50"}]}],
        }),
        ("positive-control-full-ready", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "250.00"}, "supporting": [{"value": "200"}, {"value": "50"}]}],
            "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED", "dataset_import_errors": 0},
            "mapping_residuals": [],
            "render_checks": {"pdf_export_ok": True, "export_verified": True, "visual_defects": []},
            "operator_checks": {"preparer_id": "user-a", "reviewer_id": "user-b", "sole_builder_self_review": False, "independent_reviewer_verified": True},
            "verdict_scope": "report_readiness",
            "required_dimensions": ["calculation", "lineage", "reconciliation", "render_accessibility", "operator_release"],
        }),
        ("positive-control-intake-equilibrium-clean", "validate_data_load", {
            "csv_text": "entity,role,sign_mult,beg,chg,end,amt\nE1,DETAIL,1,100,25,125,125\nE1,DETAIL,-1,0,-125,-125,-125\nE1,CONTROL_TOTAL,1,0,0,0,0.01\n",
            "columns": [
                {"name": "entity", "type": "string", "required": True},
                {"name": "role", "type": "string", "required": True},
                {"name": "sign_mult", "type": "string", "required": True},
                {"name": "beg", "type": "decimal", "required": True},
                {"name": "chg", "type": "decimal", "required": True},
                {"name": "end", "type": "decimal", "required": True},
                {"name": "amt", "type": "decimal", "required": True},
            ],
            "amount_column": "amt",
            "intake_contract": {
                "row_role_column": "role",
                "sign_multiplier_column": "sign_mult",
                "equilibrium_group_columns": ["entity"],
                "rollforward_columns": {"beginning": "beg", "net_change": "chg", "ending": "end"},
                "approved_residual_tolerance": "0.02",
                "tolerance_approval_ref": "APR-2026-01",
            },
        }),
    ]

    py_results = [dispatch_tool(tool, args) for _, tool, args in calls]
    wk_results = _worker_call_batch([(tool, args) for _, tool, args in calls])

    assert len(py_results) == len(wk_results) == len(calls)

    expected_verdicts = {
        "missing-dependency": "INCOMPLETE",
        "input-plane-conflict": "HOLD",
        "period-contract-absent": "INCOMPLETE",
        "period-known-mismatch": "HOLD",
        "route-proposed-only": "INCOMPLETE",
        "required-check-identity": "INCOMPLETE",
        "documented-exception-approval": "INCOMPLETE",
        "handoff-destination-operation": "INCOMPLETE",
        "calendar-semantic-false-lead": "INCOMPLETE",
        "role-scoped-input-identity": "INCOMPLETE",
        "blank-owner-amount-approval": "INCOMPLETE",
        "active-history-row-is-not-current-input": "HOLD",
        "recovery-announcement-is-not-restore-proof": "INCOMPLETE",
        "append-overlap-and-replay": "HOLD",
        "append-unknown-existing-coverage": "INCOMPLETE",
        "replace-exact-dataset-boundary": "HOLD",
        "dataset-import-type-contract": "HOLD",
        "mapping-complete-key-cardinality": "HOLD",
        "mapping-result-completeness": "HOLD",
        "exact-consumer-binding": "HOLD",
        "units-and-sign-convention-contract": "HOLD",
        "detail-vs-control-and-approved-tolerance": "HOLD",
        "empty-set-empty-source": "INCOMPLETE",
        "empty-set-and-stale-cache-control-gate": "HOLD",
        "publishability-versus-math-tieout-render-gate": "HOLD",
        "rollforward-copy-defaults-and-connector-enablement": "HOLD",
        "positive-control-math-only-compat": "READY",
        "positive-control-full-ready": "READY",
        "positive-control-intake-equilibrium-clean": "READY",
    }

    by_id: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for (cid, tool, _), py_r, wk_r in zip(calls, py_results, wk_results):
        assert py_r["verdict"] == wk_r["verdict"] == expected_verdicts[cid], (
            f"Verdict mismatch on {cid} ({tool}): expected={expected_verdicts[cid]}, py={py_r['verdict']}, wk={wk_r['verdict']}"
        )
        by_id[cid] = (py_r, wk_r)

    # Assert specific critical semantic invariants across BOTH Python and Worker
    for py_r, wk_r in [by_id["missing-dependency"]]:
        assert py_r["missing_dependencies"] == wk_r["missing_dependencies"] == ["T2"]
        assert py_r["root_cause_verified"] is False and wk_r["root_cause_verified"] is False

    for py_r, wk_r in [by_id["period-contract-absent"]]:
        assert py_r["intake_contract_summary"]["structure_status"] == wk_r["intake_contract_summary"]["structure_status"] == "PASS"
        assert py_r["intake_contract_summary"]["period_check"] == wk_r["intake_contract_summary"]["period_check"] == "not_assessed"

    for py_r, wk_r in [by_id["required-check-identity"]]:
        assert py_r["missing_required_checks"] == wk_r["missing_required_checks"] == ["C2"]
        assert py_r["duplicate_check_ids"] == wk_r["duplicate_check_ids"] == ["C1"]

    for py_r, wk_r in [by_id["units-and-sign-convention-contract"]]:
        expected = {"unit_scale_mismatch", "invalid_sign_multiplier", "wildcard_character_in_key", "date_serial_key_coercion"}
        assert expected.issubset(_issue_codes(py_r))
        assert expected.issubset(_issue_codes(wk_r))

    for py_r, wk_r in [by_id["detail-vs-control-and-approved-tolerance"]]:
        expected = {"detail_control_residual_unapproved", "group_equilibrium_imbalance", "rollforward_conservation_mismatch"}
        assert expected.issubset(_issue_codes(py_r))
        assert expected.issubset(_issue_codes(wk_r))
        assert py_r["role_summary"]["control_rows_excluded_from_detail_sum"] is True
        assert wk_r["role_summary"]["control_rows_excluded_from_detail_sum"] is True

    for py_r, wk_r in [by_id["empty-set-and-stale-cache-control-gate"]]:
        expected = {"stale_cached_zero_total", "hardcoded_control_pass", "unmatched_queue_overflow"}
        assert expected.issubset(_hold_codes(py_r))
        assert expected.issubset(_hold_codes(wk_r))
        assert py_r["duplicate_check_ids"] == wk_r["duplicate_check_ids"] == ["XST-001"]

    for py_r, wk_r in [by_id["publishability-versus-math-tieout-render-gate"]]:
        assert py_r["totals_tie"] is True and wk_r["totals_tie"] is True
        assert py_r["report_ready"] is False and wk_r["report_ready"] is False
        assert py_r["check_statuses"]["render_accessibility"] == wk_r["check_statuses"]["render_accessibility"] == "HOLD"
        assert py_r["check_statuses"]["operator_release"] == wk_r["check_statuses"]["operator_release"] == "HOLD"

    for py_r, wk_r in [by_id["rollforward-copy-defaults-and-connector-enablement"]]:
        expected = {
            "rollforward_copy_mode_conflict",
            "rollforward_copy_defaults_unconfirmed",
            "workspace_credential_boundary_mismatch",
            "connector_not_enabled_in_workspace",
            "ambiguous_upload_destination",
        }
        assert expected == _hold_codes(py_r) == _hold_codes(wk_r)

    for py_r, wk_r in [by_id["positive-control-math-only-compat"]]:
        assert py_r["verdict_scope"] == wk_r["verdict_scope"] == "math_only"
        assert py_r["report_ready"] is False and wk_r["report_ready"] is False

    for py_r, wk_r in [by_id["positive-control-full-ready"]]:
        assert py_r["report_ready"] is True and wk_r["report_ready"] is True


def test_adversarial_edge_parity_nb02_nb03_nb04_nb06() -> None:
    cols = [{"name": "entity", "type": "string", "required": True}, {"name": "amt", "type": "decimal", "required": True}]
    edge_calls: list[tuple[str, str, dict[str, Any]]] = [
        # NB-02: whitespace-padded decimal MUST be HOLD in BOTH runtimes
        ("nb02-whitespace-decimal", "validate_data_load", {"csv_text": "entity,amt\nE1, 100 \n", "columns": cols}),
        # NB-03: sub-1e-12 non-zero value MUST NOT silently return READY in either runtime
        ("nb03-sub-1e12-nonzero", "validate_data_load", {
            "csv_text": "entity,amt\nE1,1e-13\n",
            "columns": cols,
            "amount_column": "amt",
            "intake_contract": {"equilibrium_group_columns": ["entity"]},
        }),
        # NB-04: 1e150 exponent supported in BOTH runtimes (<= 512)
        ("nb04-exp-1e150", "validate_data_load", {"csv_text": "entity,amt\nE1,1e150\n", "columns": cols}),
        # NB-06: partial lineage missing destination_status MUST return INCOMPLETE in BOTH runtimes
        ("nb06-partial-lineage", "check_report_readiness", {
            "tie_outs": [{"id": "t1", "reported": {"value": "10"}, "supporting": [{"value": "10"}]}],
            "lineage_checks": {"source_status": "COMPLETED"},
        }),
    ]
    py_out = [dispatch_tool(tool, args) for _, tool, args in edge_calls]
    wk_out = _worker_call_batch([(tool, args) for _, tool, args in edge_calls])
    expected = {
        "nb02-whitespace-decimal": "HOLD",
        "nb03-sub-1e12-nonzero": "HOLD",
        "nb04-exp-1e150": "READY",
        "nb06-partial-lineage": "INCOMPLETE",
    }
    for (cid, _, _), py_r, wk_r in zip(edge_calls, py_out, wk_out):
        assert py_r["verdict"] == wk_r["verdict"] == expected[cid], (
            f"Mismatch on {cid}: expected={expected[cid]} py={py_r['verdict']} wk={wk_r['verdict']}"
        )
    assert "lineage_status_missing" in py_out[3]["unverified"]
    assert "lineage_status_missing" in wk_out[3]["unverified"]


def test_disallowed_top_level_args_rejected_by_both_runtimes() -> None:
    bad_args = {"csv_text": "period,amt\nFY2025,10\n", "period_column": "period", "intended_period": "FY2026"}
    with pytest.raises(ValueError, match="Unknown argument"):
        dispatch_tool("validate_data_load", bad_args)

    script = f"""
import * as wk from {json.dumps(WORKER_SRC.as_uri())};
const req = new Request("https://lockfield.co/mcp", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json" }},
  body: JSON.stringify({{ jsonrpc: "2.0", id: 1, method: "tools/call", params: {{ name: "validate_data_load", arguments: {json.dumps(bad_args)} }} }}),
}});
const res = await wk.handleRequest(req);
console.log(JSON.stringify(await res.json()));
"""
    raw = subprocess.check_output(["node", "--input-type=module", "-e", script], text=True)
    wk_res = json.loads(raw)["result"]
    assert wk_res["isError"] is True
    assert "Unknown argument" in wk_res["content"][0]["text"]
