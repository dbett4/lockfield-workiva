"""Lockfield for Workiva 1.2.0 — the 6 compound deterministic job tools.

Replaces 27–34 chatty single-endpoint API wrappers with 6 job-named deterministic
operations that execute the entire multi-hop read/check/lineage graph in 1 call,
returning explicit READY / HOLD / INCOMPLETE verdicts, source references,
exceptions, and what could not be verified.
"""

from __future__ import annotations

import json
import time
from typing import Any

from decimal import InvalidOperation

from .csv_screen import ValidationError, validate_csv_load
from .decimal_math import evaluate_tie_out, parse_number
from .fixtures import (
    DEMO_CSV_SAMPLE,
    DEMO_MAPPING_SAMPLE,
    DEMO_SCHEMA_SAMPLE,
    build_sample_xlsx_bytes,
    get_demo_workspace,
)
from .kb_data import search_kb
from .xlsx_preflight import inspect_xlsx, inspect_xlsx_bytes


def _canon_val(v: Any) -> Any:
    if isinstance(v, dict):
        return json.dumps(v, sort_keys=True)
    return v


def _evaluate_trace_contract(
    ec: dict[str, Any],
    cell_obj: dict[str, Any],
    query: dict[str, Any] | None,
    root_causes: list[dict[str, Any]],
    unverified: list[str],
) -> dict[str, Any]:
    """Evaluate expected period, consumer binding, and composite-key cardinality contracts."""
    out: dict[str, Any] = {}

    exp_p = ec.get("expected_period") if ec.get("expected_period") is not None else ec.get("intended_year")
    obs_p = (
        ec.get("observed_period")
        if ec.get("observed_period") is not None
        else ec.get("observed_year", (query or {}).get("period") or cell_obj.get("period"))
    )
    if ec.get("period_required") and (exp_p is None or exp_p == ""):
        out["period_check"] = "not_assessed"
        unverified.append("period_contract_absent")
    elif exp_p is not None and exp_p != "":
        if obs_p is None or obs_p == "":
            out["period_check"] = "not_assessed"
            unverified.append("observed_period_missing")
        elif str(obs_p) != str(exp_p):
            out["period_check"] = "HOLD"
            root_causes.append({
                "code": "period_mismatch",
                "observed_period": obs_p,
                "expected_period": exp_p,
                "detail": f"Observed period {obs_p!r} does not match expected period {exp_p!r}.",
            })
        else:
            out["period_check"] = "PASS"

    if "expected_binding" in ec and ec["expected_binding"] is not None:
        exp_b = ec["expected_binding"]
        obs_b = ec.get("observed_binding") or {}
        missing_b = [k for k, v in exp_b.items() if v is not None and (k not in obs_b or obs_b[k] is None or obs_b[k] == "")]
        mismatches = [
            {"field": k, "expected": exp_b[k], "observed": obs_b[k]}
            for k in exp_b
            if k not in missing_b and _canon_val(obs_b.get(k)) != _canon_val(exp_b[k])
        ]
        if mismatches:
            first = mismatches[0]
            code = "consumer_object_mismatch" if first["field"] == "consumer_object" else "consumer_binding_mismatch"
            root_causes.append({
                "code": code,
                "field": first["field"],
                "expected": first["expected"],
                "observed": first["observed"],
                "mismatches": mismatches,
                "amount_equality_resolves_identity": False,
                "detail": f"Consumer binding mismatch on {first['field']}: expected {first['expected']!r}, observed {first['observed']!r}.",
            })
            out["binding_status"] = "HOLD"
        elif missing_b:
            unverified.append("incomplete_consumer_binding")
            out["binding_status"] = "INCOMPLETE"
            out["missing_binding_fields"] = missing_b
        else:
            out["binding_status"] = "PASS"

    if "key_cardinality" in ec and ec["key_cardinality"] is not None:
        kc = ec["key_cardinality"]
        req_fields = kc.get("required_key_fields") or []
        sup_key = kc.get("supplied_key") or {}
        missing_kf = [f for f in req_fields if f not in sup_key or sup_key[f] is None or sup_key[f] == ""]
        if missing_kf:
            unverified.append("missing_key_fields")
            out["cardinality"] = {
                "mapping_status": "INCOMPLETE",
                "reason": "missing_key_component",
                "missing_key_fields": missing_kf,
                "arbitrary_row_selection": False,
            }
        else:
            matches = kc.get("matches")
            m_count = int(kc["matches_observed"]) if matches is None and kc.get("matches_observed") is not None else len(matches or [])
            complete_search = bool(kc.get("complete_search", True))
            mapping_req = bool(kc.get("mapping_required", True))
            if m_count > 1:
                code = "ambiguous_complete_key" if complete_search else "known_ambiguous_key"
                root_causes.append({
                    "code": code,
                    "match_count": m_count,
                    "aggregate_or_first_match_selected": False,
                    "evidence_complete": complete_search,
                    "detail": f"Key matched {m_count} records; refusing arbitrary or equal-amount selection.",
                })
                if not complete_search:
                    unverified.append("partial_search_result")
                out["cardinality"] = {"mapping_status": "HOLD", "reason": code, "evidence_complete": complete_search}
            elif m_count == 0 and mapping_req:
                if complete_search:
                    root_causes.append({
                        "code": "required_mapping_not_found",
                        "inferred_mapping": False,
                        "accounting_error_proven": False,
                        "detail": "Required complete key matched 0 records in complete search.",
                    })
                    out["cardinality"] = {"mapping_status": "HOLD", "reason": "required_mapping_not_found"}
                else:
                    unverified.append("partial_search_no_match")
                    out["cardinality"] = {"mapping_status": "INCOMPLETE", "uniqueness_verified": False}
            elif m_count == 1 and not complete_search:
                unverified.append("partial_search_uniqueness_unverified")
                out["cardinality"] = {"mapping_status": "INCOMPLETE", "uniqueness_verified": False}
            else:
                out["cardinality"] = {
                    "mapping_status": "PASS",
                    "scope": "supplied_key_identity_only",
                    "overall_report_ready": False,
                    "owner_approval_verified": False,
                }
        src_u = kc.get("source_unmatched_count")
        disp_u = kc.get("displayed_unmatched_count")
        if src_u is not None and disp_u is not None and int(src_u) > int(disp_u):
            missing_rows = int(src_u) - int(disp_u)
            root_causes.append({
                "code": "unmatched_worklist_truncated",
                "source_unmatched_count": int(src_u),
                "displayed_unmatched_count": int(disp_u),
                "missing_worklist_rows": missing_rows,
                "all_rows_disposed": False,
                "detail": f"Unmatched worklist truncated: {disp_u} shown of {src_u}.",
            })
            unverified.append("truncated_unmatched_worklist")

    return out


def trace_stale_value(
    *,
    spreadsheet_id: str = "spreadsheet-demo",
    sheet_id: str = "sheet-demo",
    cell: str = "B2",
    workspace_snapshot: dict[str, Any] | None = None,
    expected_contract: dict[str, Any] | None = None,
    mode: str = "demo",
) -> dict[str, Any]:
    """Trace a Workiva report cell through link -> connection -> query -> dataset -> chain in 1 call."""
    started = time.perf_counter()
    if mode == "demo" and workspace_snapshot is not None:
        mode = "caller_snapshot"
    ws = workspace_snapshot if workspace_snapshot is not None else get_demo_workspace()
    sheets = ws.get("spreadsheets", {}).get(spreadsheet_id, {}).get("sheets", {})
    sheet = sheets.get(sheet_id)
    if not sheet:
        return {
            "tool": "trace_stale_value",
            "mode": mode,
            "verdict": "INCOMPLETE",
            "root_cause_verified": False,
            "missing_dependencies": [],
            "reason": f"Sheet {sheet_id!r} not found in spreadsheet {spreadsheet_id!r}.",
            "unverified": ["cell_lineage", "connection_status", "query_status", "dataset_errors", "chain_runs"],
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }

    cell_obj = next((c for c in sheet.get("cells", []) if c.get("cell") == cell), None)
    if not cell_obj:
        return {
            "tool": "trace_stale_value",
            "mode": mode,
            "verdict": "INCOMPLETE",
            "root_cause_verified": False,
            "missing_dependencies": [],
            "reason": f"Cell {cell!r} not found in sheet {sheet_id!r}.",
            "unverified": ["cell_lineage"],
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }

    src = cell_obj.get("source") or {}
    conn_id = src.get("dataConnectionId")
    query_id = src.get("queryId")
    conn = ws.get("connections", {}).get(conn_id) if conn_id else None
    query = ws.get("queries", {}).get(query_id) if query_id else None

    tables_checked: list[dict[str, Any]] = []
    dataset_errors: list[dict[str, Any]] = []
    missing_dependencies: list[str] = []
    if query:
        for dep in query.get("dependencies", []):
            tid = dep.get("tableId")
            tbl = ws.get("wdata_tables", {}).get(tid)
            if tbl:
                errs = []
                for ds in tbl.get("datasets", []):
                    for err in ds.get("import_errors", []):
                        errs.append({"dataset_id": ds["id"], **err})
                dataset_errors.extend(errs)
                tables_checked.append({
                    "table_id": tid,
                    "name": tbl.get("name"),
                    "dataset_updated": tbl.get("datasetUpdated"),
                    "dataset_count": len(tbl.get("datasets", [])),
                    "import_error_count": len(errs),
                })
            elif tid:
                missing_dependencies.append(tid)

    chain_info = None
    if conn and conn.get("chainId"):
        chain = ws.get("chains", {}).get(conn["chainId"])
        if chain:
            latest_run = (chain.get("runs") or [None])[0]
            chain_info = {
                "chain_id": chain["id"],
                "name": chain.get("name"),
                "latest_run_id": latest_run["id"] if latest_run else None,
                "latest_run_state": latest_run["state"] if latest_run else None,
                "failing_node": latest_run.get("failingNode") if latest_run else None,
                "result_text": latest_run.get("resultText") if latest_run else None,
            }

    root_causes: list[dict[str, Any]] = []
    unverified: list[str] = []

    for tid in missing_dependencies:
        unverified.append(f"missing_table_dependency:{tid}")

    if ws.get("pagination_truncated"):
        root_causes.append({"code": "pagination_truncated", "detail": "Upstream list pagination stopped before completion; lineage is incomplete."})
        unverified.append("truncated_upstream_pages")

    if cell_obj.get("linkPublished") is False:
        root_causes.append({
            "code": "unpublished_link",
            "detail": f"Cell {sheet.get('name', sheet_id)}!{cell} has unpublished link changes (last published {cell_obj.get('lastPublishedAt')}).",
        })

    if conn:
        lr = conn.get("lastRun") or {}
        src_st = lr.get("sourceStatus")
        dst_st = lr.get("destinationStatus")
        if dst_st != "COMPLETED" or src_st != "COMPLETED":
            root_causes.append({
                "code": "connection_refresh_not_complete",
                "connection_id": conn_id,
                "job_id": lr.get("jobId"),
                "source_status": src_st,
                "destination_status": dst_st,
                "error": lr.get("error"),
                "detail": f"Connection {conn_id} refresh job {lr.get('jobId')} has sourceStatus={src_st}, destinationStatus={dst_st}.",
            })
    else:
        unverified.append("connection_status")

    if query and query.get("latest_job"):
        lj = query["latest_job"]
        if lj.get("status") != "COMPLETED":
            root_causes.append({
                "code": "query_not_completed",
                "query_id": query_id,
                "job_id": lj.get("id"),
                "status": lj.get("status"),
                "detail": f"Upstream query {query_id} latest job is {lj.get('status')!r}, not COMPLETED.",
            })
        parts = (cell_obj.get("label") or "").split()
        label = parts[0] if parts else ""
        label_matches = [row for row in lj.get("rows", []) if label and str(row.get("department", "")).lower() == label.lower()]
        if len(label_matches) > 1:
            root_causes.append({
                "code": "ambiguous_label_match",
                "label": label,
                "match_count": len(label_matches),
                "detail": f"Label prefix {label!r} matched {len(label_matches)} query rows; explicit composite key is required.",
            })
        elif len(label_matches) == 1:
            q_val = label_matches[0].get("actual")
            c_val = cell_obj.get("calculatedValue")
            if q_val is not None and c_val is not None and str(q_val) != str(c_val):
                root_causes.append({
                    "code": "query_report_value_drift",
                    "cell": f"{sheet.get('name', sheet_id)}!{cell}",
                    "report_value": c_val,
                    "latest_query_value": q_val,
                    "detail": f"Report shows {c_val} while latest completed query result has {q_val}.",
                })
    else:
        unverified.append("query_result")

    if dataset_errors:
        root_causes.append({
            "code": "dataset_import_errors",
            "count": len(dataset_errors),
            "sample": dataset_errors[:5],
            "detail": f"Upstream Wdata dataset has {len(dataset_errors)} import error(s).",
        })

    if chain_info:
        if chain_info.get("latest_run_state") is None:
            unverified.append("chain_runs")
        elif chain_info.get("latest_run_state") == "failed":
            root_causes.append({
                "code": "upstream_chain_failed",
                "chain_id": chain_info["chain_id"],
                "run_id": chain_info["latest_run_id"],
                "failing_node": chain_info["failing_node"],
                "detail": f"Upstream Chain {chain_info['chain_id']} latest run failed ({chain_info['result_text']}).",
            })
            unverified.append("raw_chain_command_logs")
    elif conn and conn.get("chainId"):
        unverified.append("chain_runs")

    contract_result = (
        _evaluate_trace_contract(expected_contract, cell_obj, query, root_causes, unverified)
        if expected_contract is not None
        else None
    )

    verdict = "HOLD" if root_causes else ("INCOMPLETE" if unverified else "READY")
    out: dict[str, Any] = {
        "tool": "trace_stale_value",
        "mode": mode,
        "verdict": verdict,
        "root_cause_verified": verdict == "READY" and not unverified,
        "missing_dependencies": missing_dependencies,
        "target": {
            "spreadsheet_id": spreadsheet_id,
            "sheet_id": sheet_id,
            "sheet_name": sheet.get("name"),
            "cell": cell,
            "observed_value": cell_obj.get("calculatedValue"),
            "link_published": cell_obj.get("linkPublished"),
        },
        "lineage": {
            "connection": {
                "id": conn_id,
                "name": conn.get("name") if conn else None,
                "last_run": conn.get("lastRun") if conn else None,
            } if conn else None,
            "query": {
                "id": query_id,
                "name": query.get("name") if query else None,
                "updated": query.get("updated") if query else None,
                "latest_job_status": (query.get("latest_job") or {}).get("status") if query else None,
            } if query else None,
            "tables": tables_checked,
            "chain": chain_info,
        },
        "root_causes": root_causes,
        "unverified": unverified,
        "recommended_next_step": (
            "Resolve the root_causes listed above (fix dataset errors/schema, re-run refresh after confirmation, and publish links) before certifying the report."
            if root_causes
            else (
                "Supply missing dependencies or expected_contract fields in unverified before certifying the report."
                if unverified
                else "No staleness detected in verified lineage."
            )
        ),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
    }
    if contract_result is not None:
        out["contract_checks"] = contract_result
    return out


def validate_data_load(
    *,
    csv_text: str | None = None,
    columns: list[dict[str, Any]] | None = None,
    key_columns: list[str] | None = None,
    mapping: dict[str, str] | None = None,
    mapping_column: str | None = None,
    amount_column: str | None = None,
    table_id: str | None = None,
    workspace_snapshot: dict[str, Any] | None = None,
    max_issues: int = 50,
    intake_contract: dict[str, Any] | None = None,
    mode: str = "demo",
) -> dict[str, Any]:
    """Validate CSV data load against Wdata schema, keys, intake contracts, mapping residuals, and dataset errors in 1 call."""
    started = time.perf_counter()
    if mode == "demo" and (csv_text is not None or columns is not None or workspace_snapshot is not None or intake_contract is not None):
        mode = "caller_csv"
    is_demo = csv_text is None and columns is None and workspace_snapshot is None and intake_contract is None
    ws = workspace_snapshot if workspace_snapshot is not None else (get_demo_workspace() if table_id or is_demo else None)
    dataset_errors: list[dict[str, Any]] = []

    if is_demo:
        csv_text = DEMO_CSV_SAMPLE
        columns = DEMO_SCHEMA_SAMPLE
        mapping = mapping if mapping is not None else DEMO_MAPPING_SAMPLE
        mapping_column = mapping_column or "department"
        amount_column = amount_column or "actual"
        table_id = table_id or "table-demo"

    if columns is None and ws and table_id:
        tbl = ws.get("wdata_tables", {}).get(table_id)
        if tbl:
            columns = tbl.get("columns")

    if ws and table_id:
        tbl = ws.get("wdata_tables", {}).get(table_id)
        if tbl:
            for ds in tbl.get("datasets", []):
                for err in ds.get("import_errors", []):
                    dataset_errors.append({"dataset_id": ds["id"], **err})

    if not columns:
        return {
            "tool": "validate_data_load",
            "mode": mode,
            "verdict": "INCOMPLETE",
            "error": "No schema columns supplied and table_id not found in workspace snapshot.",
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }
    if csv_text is None:
        return {
            "tool": "validate_data_load",
            "mode": mode,
            "verdict": "INCOMPLETE",
            "error": "No csv_text supplied.",
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }

    try:
        screen = validate_csv_load(
            csv_text,
            columns,
            key_columns=key_columns,
            mapping=mapping,
            mapping_column=mapping_column,
            amount_column=amount_column,
            max_issues=max_issues,
            intake_contract=intake_contract,
        )
    except ValidationError as exc:
        return {
            "tool": "validate_data_load",
            "mode": mode,
            "verdict": "HOLD",
            "error": str(exc),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }

    verdict = screen["verdict"]
    blockers: list[dict[str, Any]] = []
    if screen["issue_count"] > 0:
        blockers.append({"code": "csv_or_mapping_issues", "count": screen["issue_count"]})
    if dataset_errors:
        verdict = "HOLD"
        blockers.append({"code": "existing_dataset_import_errors", "count": len(dataset_errors), "sample": dataset_errors[:5]})

    return {
        "tool": "validate_data_load",
        "mode": mode,
        "table_id": table_id,
        **screen,
        "verdict": verdict,
        "dataset_import_errors": dataset_errors,
        "blockers": blockers,
        "unverified": ["native_wdata_upload_not_executed"],
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _dec_equal(a: Any, b: Any) -> bool:
    try:
        return parse_number(a) == parse_number(b)
    except (InvalidOperation, ValueError):
        return str(a) == str(b)


def _eval_readiness_extensions(
    *,
    required_checks: list[str] | None,
    check_results: list[dict[str, Any]] | None,
    documented_exceptions: list[dict[str, Any]] | None,
    render_checks: dict[str, Any] | None,
    operator_checks: dict[str, Any] | None,
    control_checks: dict[str, Any] | None,
    holds: list[dict[str, Any]],
    unverified: list[str],
    check_statuses: dict[str, str],
) -> tuple[bool, list[str], list[str]]:
    missing_req: list[str] = []
    dup_ids: list[str] = []

    if required_checks is not None or check_results is not None:
        counts: dict[str, int] = {}
        statuses_by_id: dict[str, list[str]] = {}
        for item in check_results or []:
            cid = str(item.get("id", ""))
            if not cid:
                continue
            counts[cid] = counts.get(cid, 0) + 1
            statuses_by_id.setdefault(cid, []).append(str(item.get("status", "")).upper())
            if item.get("has_formula") is False:
                holds.append({"code": "hardcoded_control_pass", "check_id": cid, "detail": f"Check {cid} reports static literal without formula evaluation."})
            elif str(item.get("status", "")).upper() != "PASS":
                holds.append({"code": "required_check_failed", "check_id": cid, "status": item.get("status")})
        dup_ids = sorted(cid for cid, cnt in counts.items() if cnt > 1)
        missing_req = [cid for cid in (required_checks or []) if cid not in counts]
        if dup_ids:
            unverified.append("duplicate_check_ids")
        if missing_req:
            unverified.append("missing_required_checks")

    owner_approval_verified = False
    if documented_exceptions is not None:
        all_ok = True
        for exc in documented_exceptions:
            if exc.get("approval_required", True):
                if not exc.get("owner_approval"):
                    all_ok = False
                    unverified.append("owner_approval_missing")
        owner_approval_verified = all_ok and len(documented_exceptions) > 0

    if render_checks is not None:
        rc = render_checks
        render_hold = False
        if rc.get("pdf_export_ok") is False:
            render_hold = True
            holds.append({"code": "pdf_export_failed", "detail": "PDF export failed publishability check."})
        if rc.get("visual_defects"):
            render_hold = True
            holds.append({"code": "render_visual_defects", "defects": list(rc["visual_defects"]), "detail": "Rendered output has unresolved layout/visual defects."})
        if rc.get("static_companion_workbook") is True:
            render_hold = True
            holds.append({"code": "static_companion_unreconciled", "detail": "Zero-formula static companion workbook requires reconciliation after changes."})
        if int(rc.get("pending_owner_confirmations") or 0) > 0:
            render_hold = True
            holds.append({"code": "pending_owner_confirmations", "count": int(rc["pending_owner_confirmations"]), "detail": "Pending owner confirmations remain open."})
        if render_hold:
            check_statuses["render_accessibility"] = "HOLD"
        elif rc.get("export_verified") is True and rc.get("pdf_export_ok", True) is True:
            check_statuses["render_accessibility"] = "PASS"
        else:
            check_statuses["render_accessibility"] = "not_assessed"
            unverified.append("render_not_verified")

    if operator_checks is not None:
        oc = operator_checks
        same_actor = bool(oc.get("preparer_id") and oc.get("reviewer_id") and oc["preparer_id"] == oc["reviewer_id"])
        if oc.get("sole_builder_self_review") is True or same_actor:
            check_statuses["operator_release"] = "HOLD"
            holds.append({"code": "independent_verification_required", "detail": "Financial verification requires an independent reviewer distinct from sole builder."})
        elif oc.get("independent_reviewer_verified") is False:
            check_statuses["operator_release"] = "not_assessed"
            unverified.append("independent_reviewer_missing")
        elif oc.get("independent_reviewer_verified") is True:
            check_statuses["operator_release"] = "PASS"

    if control_checks is not None:
        cc = control_checks
        if cc.get("source_row_count") == 0:
            unverified.append("empty_source_no_data")
        if cc.get("cached_total") is not None and cc.get("recomputed_total") is not None:
            if not _dec_equal(cc["cached_total"], cc["recomputed_total"]):
                holds.append({
                    "code": "stale_cached_zero_total",
                    "cached_total": str(cc["cached_total"]),
                    "recomputed_total": str(cc["recomputed_total"]),
                    "detail": f"Cached control total {cc['cached_total']} disagrees with recomputed sum {cc['recomputed_total']}.",
                })
        if cc.get("hardcoded_pass_without_formula") is True:
            holds.append({"code": "hardcoded_control_pass", "detail": "Control gate reports literal PASS without formula provenance."})
        src_u = cc.get("source_unmatched_count")
        disp_u = cc.get("displayed_unmatched_count")
        if src_u is not None and disp_u is not None and int(src_u) > int(disp_u):
            holds.append({"code": "unmatched_queue_overflow", "missing_rows": int(src_u) - int(disp_u), "detail": f"Unmatched queue truncated ({disp_u} shown of {src_u})."})
        if cc.get("period_type_mismatch") is True:
            holds.append({"code": "control_period_type_mismatch", "detail": "Control period identifier is stored as text where numeric/date check expects integer or vice versa."})

    return owner_approval_verified, missing_req, dup_ids


def check_report_readiness(
    *,
    tie_outs: list[dict[str, Any]] | None = None,
    lineage_checks: dict[str, Any] | None = None,
    mapping_residuals: list[dict[str, Any]] | None = None,
    document_tables: list[dict[str, Any]] | None = None,
    pagination_truncated: bool = False,
    response_truncated: bool = False,
    pending_operations: list[str] | None = None,
    verdict_scope: str | None = None,
    required_dimensions: list[str] | None = None,
    required_checks: list[str] | None = None,
    check_results: list[dict[str, Any]] | None = None,
    documented_exceptions: list[dict[str, Any]] | None = None,
    render_checks: dict[str, Any] | None = None,
    operator_checks: dict[str, Any] | None = None,
    control_checks: dict[str, Any] | None = None,
    mode: str = "demo",
) -> dict[str, Any]:
    """Evaluate exact-decimal tie-outs PLUS every non-math HOLD and scope condition in 1 call."""
    started = time.perf_counter()
    has_caller_input = any(
        v is not None
        for v in (
            tie_outs, lineage_checks, mapping_residuals, document_tables, pending_operations,
            verdict_scope, required_dimensions, required_checks, check_results,
            documented_exceptions, render_checks, operator_checks, control_checks,
        )
    ) or pagination_truncated or response_truncated
    if mode == "demo" and has_caller_input:
        mode = "caller_input"
    if not has_caller_input:
        demo = get_demo_workspace()["report_readiness_demo"]
        tie_outs = demo["tie_outs"]
        lineage_checks = demo["lineage_checks"]
        mapping_residuals = demo["mapping_residuals"]

    tie_out_results: list[dict[str, Any]] = []
    passed_count = failed_count = not_eval_count = 0
    for idx, spec in enumerate(tie_outs or []):
        res = evaluate_tie_out(
            spec.get("reported", {}),
            spec.get("supporting", []),
            tolerance=spec.get("tolerance", "0"),
            decimal_places=int(spec.get("decimal_places", 2)),
        )
        row = {"id": spec.get("id", f"tie-out-{idx + 1}"), "label": spec.get("label"), **res}
        tie_out_results.append(row)
        if res["status"] == "passed":
            passed_count += 1
        elif res["status"] == "failed":
            failed_count += 1
        else:
            not_eval_count += 1

    holds: list[dict[str, Any]] = []
    unverified: list[str] = []

    if failed_count > 0:
        holds.append({"code": "tie_out_failed", "count": failed_count, "detail": f"{failed_count} tie-out check(s) failed."})
    if not_eval_count > 0:
        holds.append({"code": "tie_out_not_evaluated", "count": not_eval_count, "detail": f"{not_eval_count} tie-out check(s) had missing/uncalculated/error evidence."})
        unverified.append("unevaluated_tie_out_cells")

    totals_tie = failed_count == 0 and not_eval_count == 0 and passed_count > 0
    calc_status = "HOLD" if (failed_count > 0 or not_eval_count > 0) else ("PASS" if passed_count > 0 else "not_assessed")

    # Determine effective scope cleanly while preserving backwards compatibility for tie_outs-only math calls
    math_only_implicit = (
        verdict_scope is None
        and lineage_checks is None
        and required_dimensions is None
        and required_checks is None
        and check_results is None
        and documented_exceptions is None
        and render_checks is None
        and operator_checks is None
        and control_checks is None
        and not mapping_residuals
        and not document_tables
        and not pagination_truncated
        and not response_truncated
        and not pending_operations
    )
    effective_scope = verdict_scope or ("math_only" if math_only_implicit else "report_readiness")

    lineage_status = "not_assessed"
    if lineage_checks is not None:
        lc = lineage_checks
        src_st = lc.get("source_status")
        dst_st = lc.get("destination_status")
        lineage_held = False
        if (src_st and src_st != "COMPLETED") or (dst_st and dst_st != "COMPLETED"):
            lineage_held = True
            holds.append({
                "code": "refresh_incomplete_or_failed",
                "source_status": src_st,
                "destination_status": dst_st,
                "detail": f"Connection refresh is not complete (sourceStatus={src_st}, destinationStatus={dst_st}).",
            })
        if lc.get("unpublished_links"):
            lineage_held = True
            holds.append({
                "code": "unpublished_links",
                "links": lc["unpublished_links"],
                "detail": f"{len(lc['unpublished_links'])} linked source cell(s) have unpublished edits.",
            })
        if int(lc.get("dataset_import_errors", 0)) > 0:
            lineage_held = True
            holds.append({
                "code": "dataset_import_errors",
                "count": int(lc["dataset_import_errors"]),
                "detail": f"Upstream dataset has {lc['dataset_import_errors']} unresolved import error(s).",
            })
        if lc.get("query_vs_report_delta"):
            lineage_held = True
            holds.append({
                "code": "stale_report_vs_query",
                "deltas": lc["query_vs_report_delta"],
                "detail": "Report values lag latest completed Wdata query results.",
            })
        if lineage_held:
            lineage_status = "HOLD"
        elif src_st == "COMPLETED" and dst_st == "COMPLETED":
            lineage_status = "PASS"
        else:
            # Explicit empty or partial lineage dict must never pass silently
            unverified.append("lineage_status_missing")
            lineage_status = "not_assessed"
    elif effective_scope != "math_only":
        unverified.append("lineage_status_missing")

    for res in mapping_residuals or []:
        holds.append({
            "code": "unmapped_residual",
            "account": res.get("account"),
            "amount": res.get("amount"),
            "detail": res.get("reason") or f"Unmapped residual on {res.get('account')}.",
        })

    for tbl in document_tables or []:
        if tbl.get("linked") and tbl.get("rest_read_empty") and not tbl.get("export_verified"):
            holds.append({
                "code": "linked_table_unverified_export",
                "table_id": tbl.get("id"),
                "detail": "Linked document table returned empty REST cells without export verification; export decides visual truth.",
            })
            unverified.append(f"document_export:{tbl.get('id')}")

    if pagination_truncated:
        holds.append({"code": "pagination_truncated", "detail": "Upstream API pagination truncated; refusing READY on partial evidence."})
        unverified.append("truncated_pages")
    if response_truncated:
        holds.append({"code": "response_too_large", "detail": "Upstream response exceeded 2 MB safety cap; refusing READY on partial download."})
        unverified.append("truncated_response")
    if pending_operations:
        holds.append({"code": "pending_202_operations", "operations": pending_operations, "detail": f"{len(pending_operations)} async 202 operation(s) have not reached terminal completion."})
        unverified.append("pending_operations")

    reconciliation_status = (
        "HOLD"
        if (mapping_residuals or any(h["code"] in {"stale_cached_zero_total", "unmatched_queue_overflow"} for h in holds))
        else ("PASS" if mapping_residuals is not None or lineage_status == "PASS" else "not_assessed")
    )
    check_statuses = {
        "calculation": calc_status,
        "lineage": lineage_status,
        "reconciliation": reconciliation_status,
        "render_accessibility": "not_assessed",
        "operator_release": "not_assessed",
    }

    owner_approval_verified, missing_req, dup_ids = _eval_readiness_extensions(
        required_checks=required_checks,
        check_results=check_results,
        documented_exceptions=documented_exceptions,
        render_checks=render_checks,
        operator_checks=operator_checks,
        control_checks=control_checks,
        holds=holds,
        unverified=unverified,
        check_statuses=check_statuses,
    )
    if any(h["code"] in {"stale_cached_zero_total", "unmatched_queue_overflow", "hardcoded_control_pass", "control_period_type_mismatch"} for h in holds):
        check_statuses["reconciliation"] = "HOLD"

    if required_dimensions:
        for dim in required_dimensions:
            if check_statuses.get(dim, "not_assessed") == "not_assessed":
                unverified.append(f"dimension_not_assessed:{dim}")

    has_positive_check = totals_tie or (check_results and not missing_req and not dup_ids)
    verdict = "HOLD" if holds else ("INCOMPLETE" if unverified else ("READY" if has_positive_check else "INCOMPLETE"))
    report_ready = verdict == "READY" and effective_scope != "math_only" and lineage_status == "PASS"

    explanation = (
        f"Report is HOLD despite {passed_count} passing tie-out(s): " + "; ".join(h["code"] for h in holds)
        if totals_tie and holds
        else (
            "Math tie-outs passed (math_only scope; report_ready remains false without lineage/render/operator checks)."
            if verdict == "READY" and effective_scope == "math_only"
            else (
                "All checked tie-outs and gates passed."
                if verdict == "READY"
                else "; ".join(h.get("detail") or h["code"] for h in holds) or f"Incomplete verification: {', '.join(unverified)}"
            )
        )
    )
    return {
        "tool": "check_report_readiness",
        "mode": mode,
        "verdict": verdict,
        "verdict_scope": effective_scope,
        "report_ready": report_ready,
        "owner_approval_verified": owner_approval_verified,
        "totals_tie": totals_tie,
        "check_statuses": check_statuses,
        "missing_required_checks": missing_req,
        "duplicate_check_ids": dup_ids,
        "summary": {"passed": passed_count, "failed": failed_count, "not_evaluated": not_eval_count, "hold_count": len(holds)},
        "explanation": explanation,
        "tie_outs": tie_out_results,
        "holds": holds,
        "unverified": unverified,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _evaluate_operator_evidence(oe: dict[str, Any], holds: list[dict[str, Any]], unverified: list[str]) -> dict[str, Any]:
    """Evaluate operator handoff, route exercise, restore proof, rollforward defaults, and workspace/connector gates."""
    flags: dict[str, Any] = {}

    if oe.get("runbook_target") and oe.get("sampled_target_formula"):
        if not oe.get("verified_input_target"):
            holds.append({
                "code": "input_plane_conflict",
                "runbook_target": oe["runbook_target"],
                "sampled_target_formula": oe["sampled_target_formula"],
                "automatic_redirect": False,
                "detail": "Runbook target conflicts with sampled workbook formula and verified_input_target is unresolved.",
            })
            flags["automatic_redirect"] = False

    if oe.get("proposed_routes") is not None:
        if not oe.get("selected_route") or not oe.get("exercised_route"):
            unverified.append("route_not_exercised" if oe.get("selected_route") else "route_proposed_only")
            flags["route_readiness"] = "INCOMPLETE"
            flags["deployed_connector_verified"] = False
        if oe.get("service_route_passed") is True and oe.get("operator_route_timed_out") is True:
            holds.append({
                "code": "operator_route_failed_while_service_passed",
                "detail": "Service account test passed but intended operator route timed out.",
            })

    if oe.get("required_operation") == "upload_and_recipient_replay":
        if not oe.get("destination_upload_observed") or not oe.get("recipient_replay_observed"):
            unverified.append("handoff_destination_operation_incomplete")
            flags["handoff"] = "INCOMPLETE"
            flags["permission_change_authorized"] = False

    if oe.get("platform_test") == "announced" or oe.get("rollback_plan") == "documented":
        restore_ok = (
            bool(oe.get("exact_prechange_snapshot_observed"))
            and bool(oe.get("operator_restore_observed"))
            and bool(oe.get("restored_output_readback"))
        )
        if not restore_ok:
            unverified.append("recovery_restore_unverified")
            flags["operator_recovery"] = "INCOMPLETE"
            flags["completed_platform_test_verified"] = False

    if oe.get("copy_mode") == "copy_to_edit" and oe.get("wdata_bound_workbook") is True:
        holds.append({
            "code": "rollforward_copy_mode_conflict",
            "detail": "Copy to Edit selected on Wdata-bound workbook conflicts with Copy to Archive guidance.",
        })

    unchecked_defaults = oe.get("unchecked_copy_defaults") or []
    confirmed = set(oe.get("confirmed_copy_options") or [])
    if unchecked_defaults:
        missing_confirm = [item for item in unchecked_defaults if item not in confirmed]
        if missing_confirm:
            holds.append({
                "code": "rollforward_copy_defaults_unconfirmed",
                "unconfirmed_options": missing_confirm,
                "detail": f"Unchecked rollforward copy dialog options require explicit confirmation: {missing_confirm}.",
            })

    if oe.get("credential_workspace_id") and oe.get("target_workspace_id"):
        if oe["credential_workspace_id"] != oe["target_workspace_id"]:
            holds.append({
                "code": "workspace_credential_boundary_mismatch",
                "credential_workspace_id": oe["credential_workspace_id"],
                "target_workspace_id": oe["target_workspace_id"],
                "detail": "Credential workspace boundary does not match target workspace.",
            })

    if oe.get("connector_licensed") is True and oe.get("connector_enabled") is False:
        holds.append({
            "code": "connector_not_enabled_in_workspace",
            "detail": "Connector license exists at account level but connector is disabled inside target workspace.",
        })

    folders = oe.get("competing_upload_folders") or []
    if len(folders) > 1 and not oe.get("verified_upload_folder"):
        holds.append({
            "code": "ambiguous_upload_destination",
            "folders": list(folders),
            "detail": "Multiple competing upload folders exist without a pinned verified_upload_folder.",
        })

    return flags


def diagnose_chain_failure(
    *,
    chain_id: str = "chain-demo",
    environment_id: str = "environment-demo",
    workspace_snapshot: dict[str, Any] | None = None,
    operator_evidence: dict[str, Any] | None = None,
    mode: str = "demo",
) -> dict[str, Any]:
    """Diagnose a failed Workiva Chain run, operator handoff gates, and safe-rerun eligibility in 1 call."""
    started = time.perf_counter()
    if mode == "demo" and (workspace_snapshot is not None or operator_evidence is not None):
        mode = "caller_snapshot"

    holds: list[dict[str, Any]] = []
    unverified: list[str] = []
    operator_flags: dict[str, Any] = {}
    if operator_evidence is not None:
        operator_flags = _evaluate_operator_evidence(operator_evidence, holds, unverified)

    # Allow pure operator_evidence evaluation when workspace_snapshot is omitted
    if workspace_snapshot is None and operator_evidence is not None:
        verdict = "HOLD" if holds else ("INCOMPLETE" if unverified else "READY")
        return {
            "tool": "diagnose_chain_failure",
            "mode": "caller_operator_evidence",
            "verdict": verdict,
            "chain": None,
            "latest_run": None,
            "operator_flags": operator_flags,
            "holds": holds,
            "rerun_gate": {
                "safe_to_rerun_without_approval": False,
                "requires_operator_confirmation": True,
                "has_known_side_effects": True,
                "reason": "Operator confirmation is required before executing live Chain, rollforward, or file-transfer operations.",
            },
            "unverified": unverified,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }

    ws = workspace_snapshot if workspace_snapshot is not None else get_demo_workspace()
    chain = ws.get("chains", {}).get(chain_id)
    if not chain:
        return {
            "tool": "diagnose_chain_failure",
            "mode": mode,
            "verdict": "HOLD" if holds else "INCOMPLETE",
            "reason": f"Chain {chain_id!r} not found in workspace snapshot.",
            "holds": holds,
            "operator_flags": operator_flags,
            "unverified": unverified,
            "rerun_gate": {"safe_to_rerun_without_approval": False, "requires_operator_confirmation": True},
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }
    if chain.get("environmentId") != environment_id:
        return {
            "tool": "diagnose_chain_failure",
            "mode": mode,
            "verdict": "HOLD",
            "reason": f"Environment mismatch: chain belongs to {chain.get('environmentId')!r}, not {environment_id!r}.",
            "safe_to_rerun_without_approval": False,
            "holds": holds,
            "operator_flags": operator_flags,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }
    runs = chain.get("runs") or []
    latest = runs[0] if runs else None
    if not latest:
        return {
            "tool": "diagnose_chain_failure",
            "mode": mode,
            "verdict": "HOLD" if holds else "INCOMPLETE",
            "reason": "No runs recorded for chain.",
            "holds": holds,
            "operator_flags": operator_flags,
            "unverified": unverified,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }

    if latest.get("logsWithheld"):
        unverified.append("raw_command_output_and_logs")

    has_side_effects = bool(chain.get("hasSideEffects", True))
    rerun_gate = {
        "safe_to_rerun_without_approval": False,
        "requires_operator_confirmation": True,
        "has_known_side_effects": has_side_effects,
        "reason": (
            "Chain has external/write side effects; do not rerun without explicit operator confirmation and idempotency proof."
            if has_side_effects
            else "Metadata shows no external side effects, but operator confirmation is still required before executing a live Chain."
        ),
    }
    verdict = "HOLD" if (latest.get("state") != "completed" or holds) else ("INCOMPLETE" if unverified else "READY")
    return {
        "tool": "diagnose_chain_failure",
        "mode": mode,
        "verdict": verdict,
        "chain": {"id": chain["id"], "environment_id": environment_id, "name": chain.get("name"), "disabled": chain.get("disabled")},
        "latest_run": {
            "run_id": latest["id"],
            "state": latest.get("state"),
            "start_at": latest.get("startAt"),
            "end_at": latest.get("endAt"),
            "failing_node": latest.get("failingNode"),
            "result_text": latest.get("resultText"),
        },
        "holds": holds,
        "operator_flags": operator_flags,
        "rerun_gate": rerun_gate,
        "unverified": unverified,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def preflight_workbook_import(
    *,
    file_path: str | None = None,
    xlsx_base64: str | None = None,
    use_demo_sample: bool = False,
) -> dict[str, Any]:
    """Stream-preflight an XLSX workbook against all 7 official Workiva import limits in 1 call."""
    if use_demo_sample or (file_path is None and xlsx_base64 is None):
        res = inspect_xlsx_bytes(build_sample_xlsx_bytes(), label="riverton-demo-sample.xlsx")
        res["tool"] = "preflight_workbook_import"
        res["mode"] = "demo"
        return res
    try:
        res = inspect_xlsx(file_path, xlsx_base64=xlsx_base64)
    except ValueError as exc:
        return {"tool": "preflight_workbook_import", "verdict": "HOLD", "error": str(exc)}
    res["tool"] = "preflight_workbook_import"
    res["mode"] = "local_file" if file_path else "stateless_base64"
    return res


def search_workiva_kb(*, query: str, category: str | None = None, limit: int = 5) -> dict[str, Any]:
    """Search official public Workiva API rules, limits, error codes, and recovery recipes in 1 call."""
    started = time.perf_counter()
    res = search_kb(query, category=category, limit=limit)
    res["tool"] = "search_workiva_kb"
    res["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return res


READ_ONLY_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

COMPOUND_TOOLS: list[dict[str, Any]] = [
    {
        "name": "trace_stale_value",
        "title": "Trace Stale Workiva Value",
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "description": "Trace a Workiva report cell through link, data connection refresh, Wdata query, missing table dependencies, consumer binding contracts, dataset errors, and upstream Chain in 1 deterministic call.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "spreadsheet_id": {"type": "string", "default": "spreadsheet-demo"},
                "sheet_id": {"type": "string", "default": "sheet-demo"},
                "cell": {"type": "string", "default": "B2"},
                "workspace_snapshot": {"type": "object", "description": "Optional caller-supplied Workiva workspace JSON snapshot; omit to run built-in zero-credential Riverton demo."},
                "expected_contract": {"type": "object", "description": "Optional expected period, consumer_binding, and key_cardinality contract."},
            },
        },
        "handler": trace_stale_value,
    },
    {
        "name": "validate_data_load",
        "title": "Validate Wdata CSV Load",
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "description": "Validate a CSV data load against Wdata schema, exact-text keys, intake contracts (units/sign/wildcards/load-mode/role equilibrium/rollforward), mapping residuals, and dataset import errors in 1 call.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "csv_text": {"type": "string", "description": "UTF-8 CSV text (omit to run built-in demo)."},
                "columns": {"type": "array", "items": {"type": "object"}},
                "key_columns": {"type": "array", "items": {"type": "string"}},
                "mapping": {"type": "object", "additionalProperties": {"type": "string"}},
                "mapping_column": {"type": "string"},
                "amount_column": {"type": "string"},
                "table_id": {"type": "string"},
                "workspace_snapshot": {"type": "object"},
                "max_issues": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "intake_contract": {"type": "object", "description": "Optional period, entity, incoming_types, units/sign, load_mode, row_role, equilibrium, rollforward, and mapping contracts."},
            },
        },
        "handler": validate_data_load,
    },
    {
        "name": "check_report_readiness",
        "title": "Check Workiva Report Readiness",
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "description": "Run exact-decimal tie-outs together with scoped calculation/lineage/reconciliation/render/operator checks, required check IDs, documented exception approvals, and non-math HOLD gates in 1 call.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "tie_outs": {"type": "array", "items": {"type": "object"}},
                "lineage_checks": {"type": "object"},
                "mapping_residuals": {"type": "array", "items": {"type": "object"}},
                "document_tables": {"type": "array", "items": {"type": "object"}},
                "pagination_truncated": {"type": "boolean", "default": False},
                "response_truncated": {"type": "boolean", "default": False},
                "pending_operations": {"type": "array", "items": {"type": "string"}},
                "verdict_scope": {"type": "string", "enum": ["math_only", "report_readiness"]},
                "required_dimensions": {"type": "array", "items": {"type": "string"}},
                "required_checks": {"type": "array", "items": {"type": "string"}},
                "check_results": {"type": "array", "items": {"type": "object"}},
                "documented_exceptions": {"type": "array", "items": {"type": "object"}},
                "render_checks": {"type": "object"},
                "operator_checks": {"type": "object"},
                "control_checks": {"type": "object"},
            },
        },
        "handler": check_report_readiness,
    },
    {
        "name": "diagnose_chain_failure",
        "title": "Diagnose Workiva Chain Failure",
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "description": "Inspect a Workiva Chain's environment binding, latest failed run, operator handoff/restore/rollforward/workspace-connector gates, and safe-rerun approval gate in 1 call.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "chain_id": {"type": "string", "default": "chain-demo"},
                "environment_id": {"type": "string", "default": "environment-demo"},
                "workspace_snapshot": {"type": "object"},
                "operator_evidence": {"type": "object", "description": "Optional operator handoff, rollforward copy-mode, workspace OAuth, connector enablement, and restore verification evidence."},
            },
        },
        "handler": diagnose_chain_failure,
    },
    {
        "name": "preflight_workbook_import",
        "title": "Preflight Workiva XLSX Import",
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "description": "Stream-preflight a local .xlsx file or base64 XLSX payload against all 7 official Workiva spreadsheet limits (16 MB, 1,000 sheets, 3M cells, rows, columns, sheet names, 32,767 cell chars) plus DTD/XXE and formula/merge hazards in 1 call.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "file_path": {"type": "string"},
                "xlsx_base64": {"type": "string"},
                "use_demo_sample": {"type": "boolean", "default": False},
            },
        },
        "handler": preflight_workbook_import,
    },
    {
        "name": "search_workiva_kb",
        "title": "Search Workiva Operational KB",
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "description": "Ranked offline search over official public Workiva API rules, pagination/202/429/link/format traps, rollforward/publishability/connector/handoff rules, and recovery recipes in 1 call.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "query": {"type": "string"},
                "category": {"type": "string", "enum": ["platform-api", "wdata", "documents", "spreadsheets", "chains", "reporting", "architecture"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 12, "default": 5},
            },
            "required": ["query"],
        },
        "handler": search_workiva_kb,
    },
]

TOOL_BY_NAME: dict[str, dict[str, Any]] = {t["name"]: t for t in COMPOUND_TOOLS}


def dispatch_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke one of the 6 compound tools deterministically."""
    if name not in TOOL_BY_NAME:
        raise KeyError(f"Unknown tool {name!r}. Valid tools: {sorted(TOOL_BY_NAME)}")
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    schema = TOOL_BY_NAME[name].get("inputSchema") or {}
    props = schema.get("properties") or {}
    if schema.get("additionalProperties") is False:
        unknown = sorted(k for k in args if k not in props)
        if unknown:
            raise ValueError(
                f"Unknown argument(s) for {name}: {', '.join(unknown)}. "
                f"Allowed properties: {', '.join(sorted(props))}."
            )
    missing_req = [r for r in (schema.get("required") or []) if r not in args or args[r] is None]
    if missing_req:
        raise ValueError(f"Missing required argument(s) for {name}: {', '.join(missing_req)}.")
    return TOOL_BY_NAME[name]["handler"](**args)
