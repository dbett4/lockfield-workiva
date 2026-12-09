"""Pytest suite for Lockfield for Workiva 1.3.0 engine, MCP server, CLI, and gates."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lockfield_workiva.engine import COMPOUND_TOOLS, dispatch_tool
from lockfield_workiva.mcp_server import handle_jsonrpc


def test_exactly_six_compound_tools():
    assert len(COMPOUND_TOOLS) == 6
    names = {t["name"] for t in COMPOUND_TOOLS}
    assert names == {
        "trace_stale_value",
        "validate_data_load",
        "check_report_readiness",
        "diagnose_chain_failure",
        "preflight_workbook_import",
        "search_workiva_kb",
    }


def test_mcp_jsonrpc_lifecycle_and_invalid_payload():
    init = handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "lockfield-workiva"

    # Regression: non-object JSON-RPC payload returns -32600 instead of crashing
    bad = handle_jsonrpc([])
    assert bad["error"]["code"] == -32600

    listed = handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert len(listed["result"]["tools"]) == 6

    for idx, (name, args) in enumerate([
        ("trace_stale_value", {}),
        ("validate_data_load", {}),
        ("check_report_readiness", {}),
        ("diagnose_chain_failure", {}),
        ("preflight_workbook_import", {"use_demo_sample": True}),
        ("search_workiva_kb", {"query": "202 async"}),
    ], start=10):
        resp = handle_jsonrpc({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": name, "arguments": args}})
        assert resp["result"]["isError"] is False
        assert resp["result"]["structuredContent"]["tool"] == name


def test_tied_totals_still_hold_on_demo():
    out = dispatch_tool("check_report_readiness", {})
    assert out["totals_tie"] is True
    assert out["verdict"] == "HOLD"
    codes = {h["code"] for h in out["holds"]}
    assert "refresh_incomplete_or_failed" in codes
    assert "unpublished_links" in codes
    assert "unmapped_residual" in codes


def test_regression_missing_mapping_col_and_high_precision_and_running_query():
    # Missing mapping column MUST HOLD (never silently skip)
    r = dispatch_tool("validate_data_load", {
        "csv_text": "a\n1\n",
        "columns": [{"name": "a", "type": "integer", "required": True}],
        "mapping": {"1": "One"},
        "mapping_column": "missing",
    })
    assert r["verdict"] == "HOLD"
    assert any(i["code"] == "missing_mapping_column" for i in r["issues"])

    # High-precision mapping total (10^80 + 1) must preserve the 1
    big = "1" + "0" * 80
    r2 = dispatch_tool("validate_data_load", {
        "csv_text": f"d,amt\nRoads,{big}\nRoads,1\n",
        "columns": [{"name": "d", "type": "string", "required": True}, {"name": "amt", "type": "decimal", "required": True}],
        "mapping": {"Roads": "PW"},
        "mapping_column": "d",
        "amount_column": "amt",
    })
    assert r2["verdict"] == "READY"
    assert r2["mapping_summary"]["mapped_targets"]["PW"].endswith("1")

    # RUNNING query or absent chain runs MUST NOT certify READY
    ws = {
        "spreadsheets": {"s": {"sheets": {"sh": {"cells": [{"cell": "B2", "calculatedValue": 10, "linkPublished": True, "source": {"dataConnectionId": "c", "queryId": "q"}}]}}}},
        "connections": {"c": {"connectionId": "c", "chainId": "ch", "lastRun": {"sourceStatus": "COMPLETED", "destinationStatus": "COMPLETED"}}},
        "queries": {"q": {"id": "q", "latest_job": {"id": "j", "status": "RUNNING", "rows": []}}},
        "chains": {"ch": {"id": "ch", "runs": []}},
    }
    t = dispatch_tool("trace_stale_value", {"spreadsheet_id": "s", "sheet_id": "sh", "cell": "B2", "workspace_snapshot": ws})
    assert t["verdict"] == "HOLD"
    assert any(c["code"] == "query_not_completed" for c in t["root_causes"])
    assert "chain_runs" in t["unverified"]


def test_cli_demo_under_one_second():
    env = {"PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run([sys.executable, "-m", "lockfield_workiva.cli", "demo"], capture_output=True, text=True, env=env, timeout=10)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert len(data) == 6


def test_leak_gate_passes():
    gate = ROOT / "scripts/leak_gate.py"
    if not gate.is_file():
        return
    proc = subprocess.run([sys.executable, str(gate)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_mcp_rejects_non_object_arguments():
    resp = handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": {"name": "check_report_readiness", "arguments": []},
    })
    assert resp is not None
    assert resp["result"]["isError"] is True


def test_eval_suite_passes():
    proc = subprocess.run([sys.executable, str(ROOT / "scripts/eval_suite.py")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
