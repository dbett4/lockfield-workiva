"""Cross-runtime Python <-> Cloudflare Worker parity tests (MCP metadata + XLSX preflight)."""

from __future__ import annotations

import base64
import io
import json
import pathlib
import subprocess
import zipfile

from lockfield_workiva.engine import dispatch_tool
from lockfield_workiva.fixtures import build_sample_xlsx_bytes
from lockfield_workiva.kb_data import KB_ENTRIES
from lockfield_workiva.mcp_server import handle_jsonrpc, list_tools_payload
from lockfield_workiva.xlsx_preflight import inspect_xlsx_bytes

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKER_SRC = ROOT / "worker" / "src" / "index.mjs"
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
WS_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"


def _worker_rpc(method: str, params: dict | None = None) -> dict:
    script = f"""
import {{ handleRequest }} from {json.dumps(WORKER_SRC.as_uri())};
const req = new Request("https://lockfield.co/mcp", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json" }},
  body: JSON.stringify({{ jsonrpc: "2.0", id: 1, method: {json.dumps(method)}, params: {json.dumps(params or {})} }}),
}});
const res = await handleRequest(req);
console.log(await res.text());
"""
    out = subprocess.check_output(["node", "--input-type=module", "-e", script], text=True)
    return json.loads(out)


def _make_xlsx(sheet_xml: str, *, sheet_name: str = "Sheet1", shared_xml: str | None = None, extra_sheets: list[tuple[str, str]] | None = None, pkg_rel_ns: str = PKG_REL) -> bytes:
    buf = io.BytesIO()
    sheets = [(sheet_name, "worksheets/sheet1.xml", sheet_xml)]
    for idx, (sn, sx) in enumerate(extra_sheets or [], start=2):
        sheets.append((sn, f"worksheets/sheet{idx}.xml", sx))
    sheet_tags = "".join(f'<sheet name="{sn}" sheetId="{i}" r:id="rId{i}"/>' for i, (sn, _, _) in enumerate(sheets, start=1))
    rel_tags = "".join(f'<Relationship Id="rId{i}" Type="{WS_TYPE}" Target="{target}"/>' for i, (_, target, _) in enumerate(sheets, start=1))
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/workbook.xml", f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>{sheet_tags}</sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{pkg_rel_ns}">{rel_tags}</Relationships>')
        for _, target, sx in sheets:
            zf.writestr(f"xl/{target}", sx)
        if shared_xml is not None:
            zf.writestr("xl/sharedStrings.xml", shared_xml)
    return buf.getvalue()


def test_python_worker_mcp_metadata_parity() -> None:
    py_tools = list_tools_payload()
    wk_tools = _worker_rpc("tools/list")["result"]["tools"]
    assert [t["name"] for t in py_tools] == [t["name"] for t in wk_tools]
    assert [t["title"] for t in py_tools] == [t["title"] for t in wk_tools]
    assert [t["description"] for t in py_tools] == [t["description"] for t in wk_tools]
    expected_ann = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
    for py_t, wk_t in zip(py_tools, wk_tools):
        assert py_t["annotations"] == expected_ann
        assert wk_t["annotations"] == expected_ann
        py_props = set(py_t["inputSchema"]["properties"].keys())
        wk_props = set(wk_t["inputSchema"]["properties"].keys())
        if py_t["name"] == "preflight_workbook_import":
            assert py_props - {"file_path"} == wk_props
        else:
            assert py_props == wk_props, f"Schema property mismatch on {py_t['name']}: {py_props ^ wk_props}"


def test_python_worker_prompt_lifecycle_parity() -> None:
    def python_rpc(method: str, params: dict | None = None) -> dict:
        return handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    assert python_rpc("initialize") == _worker_rpc("initialize")

    listing = python_rpc("prompts/list")
    assert listing == _worker_rpc("prompts/list")
    assert len(listing["result"]["prompts"]) == 6
    for prompt in listing["result"]["prompts"]:
        for args in ({}, {"context": "Current period: Décembre"}):
            params = {"name": prompt["name"], "arguments": args}
            assert python_rpc("prompts/get", params) == _worker_rpc("prompts/get", params)

    for params in ({"name": "missing"}, {"name": "check-close-readiness", "arguments": {"context": None}}):
        assert python_rpc("prompts/get", params) == _worker_rpc("prompts/get", params)


def test_python_worker_all_6_tools_demo_and_kb_parity() -> None:
    for tool_name, args in [
        ("trace_stale_value", {}),
        ("validate_data_load", {}),
        ("check_report_readiness", {}),
        ("diagnose_chain_failure", {}),
        ("preflight_workbook_import", {"use_demo_sample": True}),
        ("search_workiva_kb", {"query": "rollforward copy defaults publishability connector"}),
    ]:
        py_r = dispatch_tool(tool_name, args)
        wk_r = _worker_rpc("tools/call", {"name": tool_name, "arguments": args})["result"]["structuredContent"]
        assert py_r["verdict"] == wk_r["verdict"] if "verdict" in py_r else True
        if tool_name == "search_workiva_kb":
            assert py_r["total_kb_entries"] == wk_r["total_kb_entries"] == len(KB_ENTRIES) == 17
            assert [m["id"] for m in py_r["matches"]] == [m["id"] for m in wk_r["matches"]]
        elif tool_name == "check_report_readiness":
            assert py_r["totals_tie"] == wk_r["totals_tie"]
            assert {h["code"] for h in py_r["holds"]} == {h["code"] for h in wk_r["holds"]}
        elif tool_name == "trace_stale_value":
            assert {c["code"] for c in py_r["root_causes"]} == {c["code"] for c in wk_r["root_causes"]}
        elif tool_name == "validate_data_load":
            assert py_r["row_count"] == wk_r["row_count"]
            assert py_r["issue_count"] == wk_r["issue_count"]
        elif tool_name == "diagnose_chain_failure":
            assert py_r["rerun_gate"]["safe_to_rerun_without_approval"] == wk_r["rerun_gate"]["safe_to_rerun_without_approval"] is False


def test_python_worker_xlsx_fixture_parity() -> None:
    fixtures: list[tuple[str, bytes, str]] = [
        ("demo_sample", build_sample_xlsx_bytes(), "READY"),
        (
            "shared_strings_with_escapes",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><f>SUM(C1:C2)</f><v>10</v></c></row></sheetData></worksheet>',
                shared_xml=f'<?xml version="1.0"?><sst xmlns="{NS}"><si><t>Line1_x000A_Line2</t><rPh sb="0" eb="1"><t>IGNORED</t></rPh></si></sst>',
            ),
            "READY",
        ),
        (
            "long_cell_shared_string_33k",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>',
                shared_xml=f'<?xml version="1.0"?><sst xmlns="{NS}"><si><t>{"A" * 33000}</t></si></sst>',
            ),
            "HOLD",
        ),
        (
            "long_cell_inline_33k",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{"B" * 33000}</t></is></c></row></sheetData></worksheet>'
            ),
            "HOLD",
        ),
        (
            "sheet_name_101_chars",
            _make_xlsx(f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData/></worksheet>', sheet_name="N" * 101),
            "HOLD",
        ),
        (
            "duplicate_sheet_name",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData/></worksheet>',
                sheet_name="Dup",
                extra_sheets=[("Dup", f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData/></worksheet>')],
            ),
            "HOLD",
        ),
        (
            "duplicate_cell_address",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="1"><c r="A1"><v>1</v></c><c r="A1"><v>2</v></c></row></sheetData></worksheet>'
            ),
            "HOLD",
        ),
        (
            "nonmonotonic_rows",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="2"><c r="A2"><v>1</v></c></row><row r="1"><c r="A1"><v>2</v></c></row></sheetData></worksheet>'
            ),
            "HOLD",
        ),
        (
            "invalid_shared_string_index",
            _make_xlsx(
                f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="1"><c r="A1" t="s"><v>99</v></c></row></sheetData></worksheet>',
                shared_xml=f'<?xml version="1.0"?><sst xmlns="{NS}"><si><t>OnlyOne</t></si></sst>',
            ),
            "HOLD",
        ),
        (
            "compressed_dtd_in_worksheet",
            _make_xlsx(
                f'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><worksheet xmlns="{NS}"><sheetData/></worksheet>'
            ),
            "HOLD",
        ),
        (
            "wrong_worksheet_namespace",
            _make_xlsx('<?xml version="1.0"?><worksheet xmlns="urn:wrong"><sheetData/></worksheet>'),
            "HOLD",
        ),
        (
            "malformed_bare_attribute",
            _make_xlsx(f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData garbage/></worksheet>'),
            "HOLD",
        ),
        (
            "duplicate_xml_attribute",
            _make_xlsx(f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData a="1" a="2"/></worksheet>'),
            "HOLD",
        ),
        (
            "undefined_xml_entity",
            _make_xlsx(f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&bogus;</t></is></c></row></sheetData></worksheet>'),
            "HOLD",
        ),
        (
            "trailing_junk_after_root",
            _make_xlsx(f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData/></worksheet>junk'),
            "HOLD",
        ),
        (
            "wrong_relationships_namespace",
            _make_xlsx(f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData/></worksheet>', pkg_rel_ns="urn:wrong"),
            "HOLD",
        ),
    ]

    for label, raw, expected_verdict in fixtures:
        py_res = inspect_xlsx_bytes(raw, label=f"{label}.xlsx")
        wk_res = _worker_rpc(
            "tools/call",
            {"name": "preflight_workbook_import", "arguments": {"xlsx_base64": base64.b64encode(raw).decode()}},
        )["result"]["structuredContent"]
        assert py_res["verdict"] == expected_verdict, f"Python mismatch on {label}: {py_res}"
        assert wk_res["verdict"] == expected_verdict, f"Worker mismatch on {label}: {wk_res}"
        if expected_verdict == "READY":
            assert py_res["sheet_count"] == wk_res["sheet_count"], label
            assert py_res["cell_records"] == wk_res["cell_records"], label
            assert py_res["formula_count"] == wk_res["formula_count"], label
            assert py_res["sheets"][0]["max_cell_characters"] == wk_res["sheets"][0]["max_cell_characters"], label
