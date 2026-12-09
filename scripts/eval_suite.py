#!/usr/bin/env python3
"""28-case failure-mode evaluation corpus + 24-prompt skill routing precision suite."""

from __future__ import annotations

import base64
import json
import pathlib
import re
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lockfield_workiva.decimal_math import evaluate_tie_out
from lockfield_workiva.engine import dispatch_tool
from lockfield_workiva.fixtures import build_sample_xlsx_bytes, get_demo_workspace

# 18 exact-decimal cases (public regulated-reporting-mcp evaluation corpus)
DECIMAL_CASES: list[dict[str, Any]] = [
    {"id": "asset-total-clean", "reported": {"value": "62500000"}, "supporting": [{"value": "12500000"}, {"value": "1250000"}, {"value": "48750000"}], "expected": {"status": "passed", "difference": "0.00"}},
    {"id": "asset-total-understated", "reported": {"value": "62490000"}, "supporting": [{"value": "12500000"}, {"value": "1250000"}, {"value": "48750000"}], "expected": {"status": "failed", "difference": "-10000.00"}},
    {"id": "cross-sheet-millions", "reported": {"value": "4.200001", "scale": "millions"}, "supporting": [{"value": "4200001"}], "expected": {"status": "passed", "difference": "0.00"}},
    {"id": "cross-sheet-small-discrepancy", "reported": {"value": "4.201", "scale": "thousands"}, "supporting": [{"value": "4.2", "scale": "thousands"}], "expected": {"status": "failed", "difference": "1.00"}},
    {"id": "rollforward-clean", "reported": {"value": "820000"}, "supporting": [{"value": "800", "scale": "thousands"}, {"value": "30000"}, {"value": "10000", "sign": "subtract"}], "expected": {"status": "passed", "difference": "0.00"}},
    {"id": "rollforward-reduction-added", "reported": {"value": "840000"}, "supporting": [{"value": "800", "scale": "thousands"}, {"value": "30000"}, {"value": "10000", "sign": "subtract"}], "expected": {"status": "failed", "difference": "20000.00"}},
    {"id": "accounting-negative", "reported": {"value": "100"}, "supporting": [{"value": "125"}, {"value": "(25)"}], "expected": {"status": "passed", "difference": "0.00"}},
    {"id": "blank-is-not-zero", "reported": {"value": "0"}, "supporting": [{"value": ""}, {"value": "0"}], "expected": {"status": "not_evaluated"}},
    {"id": "dash-is-not-zero", "reported": {"value": "10"}, "supporting": [{"value": "10"}, {"value": "-"}], "expected": {"status": "not_evaluated"}},
    {"id": "unresolved-formula", "reported": {"value": "20"}, "supporting": [{"value": "=A1*2"}], "expected": {"status": "not_evaluated"}},
    {"id": "round-after-sum", "reported": {"value": "0.01"}, "supporting": [{"value": "0.005"}, {"value": "0.005"}], "expected": {"status": "passed", "difference": "0.00"}},
    {"id": "negative-half-up", "reported": {"value": "-0.03"}, "supporting": [{"value": "-0.025"}], "expected": {"status": "passed", "difference": "0.00"}},
    {"id": "tolerance-inclusive-boundary", "reported": {"value": "100.02"}, "supporting": [{"value": "100"}], "tolerance": "0.02", "expected": {"status": "passed", "difference": "0.02"}},
    {"id": "negative-outside-tolerance", "reported": {"value": "99.97"}, "supporting": [{"value": "100"}], "tolerance": "0.02", "expected": {"status": "failed", "difference": "-0.03"}},
    {"id": "malformed-grouping", "reported": {"value": "1234"}, "supporting": [{"value": "12,34"}], "expected": {"status": "not_evaluated"}},
    {"id": "thousands-understatement", "reported": {"value": "1.25", "scale": "thousands"}, "supporting": [{"value": "1251"}], "expected": {"status": "failed", "difference": "-1.00"}},
    {"id": "spreadsheet-reference-error", "reported": {"value": "5"}, "supporting": [{"value": "#REF!"}], "expected": {"status": "not_evaluated"}},
    {"id": "large-value-small-cents", "reported": {"value": "100000000000000000000.03"}, "supporting": [{"value": "100000000000000000000.01"}, {"value": "0.02"}], "expected": {"status": "passed", "difference": "0.00"}},
]


def run_workiva_trap_cases() -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []
    clean_tie = [{"id": "t1", "reported": {"value": "2100"}, "supporting": [{"value": "1200"}, {"value": "900"}]}]

    # 19. Tied totals + running destination refresh MUST be HOLD
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "lineage_checks": {"source_status": "COMPLETED", "destination_status": "RUNNING"}})
    results.append(("trap-running-destination-masking", r["verdict"] == "HOLD" and r["totals_tie"], f"verdict={r['verdict']}"))

    # 20. Tied totals + unpublished link MUST be HOLD
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "lineage_checks": {"unpublished_links": ["Sheet1!B2"]}})
    results.append(("trap-unpublished-link", r["verdict"] == "HOLD" and r["totals_tie"], f"verdict={r['verdict']}"))

    # 21. Tied totals + unmapped residual MUST be HOLD
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "mapping_residuals": [{"account": "4999", "amount": "50.00"}]})
    results.append(("trap-unmapped-residual", r["verdict"] == "HOLD" and r["totals_tie"], f"verdict={r['verdict']}"))

    # 22. Tied totals + empty REST linked document table without export proof MUST be HOLD
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "document_tables": [{"id": "tbl-1", "linked": True, "rest_read_empty": True, "export_verified": False}]})
    results.append(("trap-empty-rest-linked-table", r["verdict"] == "HOLD", f"verdict={r['verdict']}"))

    # 23. Truncated pagination MUST refuse READY
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "pagination_truncated": True})
    results.append(("trap-pagination-truncated", r["verdict"] == "HOLD", f"verdict={r['verdict']}"))

    # 24. 2 MB response cap MUST refuse READY
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "response_truncated": True})
    results.append(("trap-2mb-response-cap", r["verdict"] == "HOLD", f"verdict={r['verdict']}"))

    # 25. Pending 202 async operation MUST refuse READY
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "pending_operations": ["op-991"]})
    results.append(("trap-pending-202-op", r["verdict"] == "HOLD", f"verdict={r['verdict']}"))

    # 26. XLSX DTD/XXE injection MUST be rejected
    bad_xlsx = base64.b64encode(build_sample_xlsx_bytes(inject_dtd=True)).decode("ascii")
    r = dispatch_tool("preflight_workbook_import", {"xlsx_base64": bad_xlsx})
    results.append(("trap-xlsx-dtd-xxe", r["verdict"] == "HOLD", f"verdict={r['verdict']}"))

    # 27. XLSX cell exceeding 32,767 chars MUST be rejected
    long_xlsx = base64.b64encode(build_sample_xlsx_bytes(long_cell_chars=33_000)).decode("ascii")
    r = dispatch_tool("preflight_workbook_import", {"xlsx_base64": long_xlsx})
    results.append(("trap-xlsx-cell-char-limit", r["verdict"] == "HOLD" and any(b["code"] == "cell_characters" for b in r["blockers"]), f"verdict={r['verdict']}"))

    # 28. CSV leading-zero key preservation & unmapped residual detection
    csv_in = "acct,dept,amt\n00123,Roads,100\n0123,UnknownDept,50\n"
    schema = [{"name": "acct", "type": "string", "required": True}, {"name": "dept", "type": "string", "required": True}, {"name": "amt", "type": "decimal", "required": True}]
    r = dispatch_tool("validate_data_load", {"csv_text": csv_in, "columns": schema, "key_columns": ["acct"], "mapping": {"Roads": "PW"}, "mapping_column": "dept", "amount_column": "amt"})
    ok = r["verdict"] == "HOLD" and r["duplicate_key_count"] == 0 and r["mapping_summary"]["unmapped_residual_amount"] == "50"
    results.append(("trap-csv-leading-zero-and-residual", ok, f"verdict={r['verdict']} dup={r['duplicate_key_count']} unmapped={r['mapping_summary']['unmapped_residual_amount']}"))

    # 29. Clean report MUST pass READY (verifies no false HOLDs!)
    r = dispatch_tool("check_report_readiness", {"tie_outs": clean_tie, "lineage_checks": {"source_status": "COMPLETED", "destination_status": "COMPLETED", "dataset_import_errors": 0}})
    results.append(("control-clean-ready", r["verdict"] == "READY" and r["totals_tie"], f"verdict={r['verdict']}"))

    # 30. Chain environment mismatch MUST be HOLD + safe_to_rerun=False
    r = dispatch_tool("diagnose_chain_failure", {"chain_id": "chain-demo", "environment_id": "wrong-env"})
    results.append(("trap-chain-env-mismatch", r["verdict"] == "HOLD" and r.get("safe_to_rerun_without_approval") is False, f"verdict={r['verdict']}"))

    return results


# Skill-routing evaluation: score each prompt against SKILL.md frontmatter description only.
SKILL_PROMPTS: list[tuple[str, str | None]] = [
    ("Why is cell B2 in Operating Results showing a stale outdated number from last week?", "workiva-trace-stale-value"),
    ("Trace this linked report figure back to its Wdata query, connection refresh, and upstream dataset.", "workiva-trace-stale-value"),
    ("Our document table figure looks stale compared to yesterday's dataset—trace its lineage.", "workiva-trace-stale-value"),
    ("Screen this CSV against our Wdata table schema for duplicate keys and unmapped account residuals before upload.", "workiva-validate-data-load"),
    ("Check our CSV data load column totals and Wdata dataset import errors.", "workiva-validate-data-load"),
    ("Validate this CSV upload against Wdata schema types and missing required keys.", "workiva-validate-data-load"),
    ("The financial statement totals tie, so why is this Workiva report still on HOLD?", "workiva-report-readiness"),
    ("Run exact-decimal tie-outs and balance rollforwards across sheets in thousands and millions.", "workiva-report-readiness"),
    ("Check report readiness and cross-sheet scale reconciliations before sign-off.", "workiva-report-readiness"),
    ("Our Workiva Chain run failed overnight—check the failing node and whether it is safe to rerun.", "workiva-diagnose-chain"),
    ("Diagnose a stalled Chain run and verify its environment binding before retrying.", "workiva-diagnose-chain"),
    ("Inspect the failed Chain execution metadata and rerun approval gate.", "workiva-diagnose-chain"),
    ("Preflight this Excel .xlsx workbook before importing into Workiva Spreadsheets to check the 3 million cell and 16 MB limits.", "workiva-preflight-import"),
    ("Check our .xlsx file for Workiva sheet count, row/column ceilings, and 32,767 cell character limits.", "workiva-preflight-import"),
    ("Validate this Excel workbook XML safety and sheet-name length before Workiva upload.", "workiva-preflight-import"),
    ("How should our script handle HTTP 202 async operations and HTTP 429 rate limits on the Workiva API?", "workiva-kb-and-recovery"),
    ("Look up Workiva @nextLink pagination rules and the 2 MB Wdata CSV download cap.", "workiva-kb-and-recovery"),
    ("How do we pair Lockfield with Workiva's official MCP and handle empty REST reads on linked tables?", "workiva-kb-and-recovery"),
    # 6 negative prompts (must NOT trigger any Workiva skill)
    ("Write a Python script to resize PNG screenshots for a landing page.", None),
    ("Configure a Cloudflare DNS A record for my marketing blog.", None),
    ("Draft an email to our designer asking for updated SVG favicons.", None),
    ("Debug a React useEffect infinite loop in our Next.js checkout page.", None),
    ("Summarize the latest quarterly Kubernetes release notes.", None),
    ("Fix the SQLite WAL checkpoint error in our local desktop app.", None),
]

_STOP = {"the", "and", "for", "with", "this", "that", "from", "into", "when", "use", "skip", "our", "its", "are", "how", "why", "before", "check", "run", "file"}
_TOK = re.compile(r"[a-z0-9_.+-]{3,}")


def score_skill_routing() -> dict[str, Any]:
    skills: dict[str, tuple[set[str], set[str]]] = {}
    for sm in sorted((ROOT / "skills").glob("*/SKILL.md")):
        text = sm.read_text(encoding="utf-8")
        fm = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        assert fm
        desc = re.search(r"^description:\s*(.+)$", fm.group(1), re.M).group(1).lower()  # type: ignore[union-attr]
        parts = desc.split("skip for", 1) if "skip for" in desc else desc.split("skip when", 1)
        pos = {t for t in _TOK.findall(parts[0]) if t not in _STOP}
        neg = {t for t in _TOK.findall(parts[1]) if t not in _STOP} if len(parts) > 1 else set()
        skills[sm.parent.name] = (pos, neg)

    correct = 0
    false_triggers = 0
    failures: list[dict[str, Any]] = []
    for prompt, expected in SKILL_PROMPTS:
        ptoks = {t for t in _TOK.findall(prompt.lower()) if t not in _STOP}
        best_skill = None
        best_score = 0.0
        for sname, (pos, neg) in skills.items():
            overlap = len(ptoks & pos)
            penalty = 0.5 * len(ptoks & neg)
            score = overlap - penalty
            if score > best_score:
                best_score = score
                best_skill = sname
        # Threshold: requires at least 2 domain token hits
        picked = best_skill if best_score >= 2.0 else None
        if picked == expected:
            correct += 1
        else:
            if expected is None and picked is not None:
                false_triggers += 1
            failures.append({"prompt": prompt, "expected": expected, "picked": picked, "score": best_score})

    precision = round(100.0 * correct / len(SKILL_PROMPTS), 1)
    return {"total": len(SKILL_PROMPTS), "correct": correct, "precision_pct": precision, "false_triggers": false_triggers, "failures": failures}


def main() -> int:
    dec_failures = []
    for case in DECIMAL_CASES:
        out = evaluate_tie_out(case["reported"], case["supporting"], tolerance=case.get("tolerance", "0"))
        exp = case["expected"]
        ok = out["status"] == exp["status"] and ("difference" not in exp or out.get("difference") == exp["difference"])
        if not ok:
            dec_failures.append({"id": case["id"], "expected": exp, "got": out})

    traps = run_workiva_trap_cases()
    trap_failures = [t for t in traps if not t[1]]
    routing = score_skill_routing()

    report = {
        "decimal_corpus": {"total": len(DECIMAL_CASES), "passed": len(DECIMAL_CASES) - len(dec_failures), "failures": dec_failures},
        "workiva_traps": {"total": len(traps), "passed": len(traps) - len(trap_failures), "failures": trap_failures},
        "total_failure_mode_cases": len(DECIMAL_CASES) + len(traps),
        "skill_routing": routing,
    }
    print(json.dumps(report, indent=2))
    ok = not dec_failures and not trap_failures and routing["precision_pct"] >= 95.0 and routing["false_triggers"] == 0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
