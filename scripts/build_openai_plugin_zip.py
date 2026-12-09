#!/usr/bin/env python3
"""Build and validate the OpenAI ChatGPT Plugin submission ZIP for Lockfield for Workiva 1.2.0.

Produces a clean, deterministic ZIP conforming to:
  - https://agent-plugins.org/schemas/1.0.0/plugin.schema.json
  - https://agent-plugins.org/schemas/1.0.0/mcp.schema.json
Contains:
  - lockfield-workiva/plugin.json
  - lockfield-workiva/mcp.json (Streamable HTTP -> https://lockfield.co/mcp, auth: none)
  - lockfield-workiva/assets/icon.png & icon-dark.png
  - lockfield-workiva/skills/workiva-*/SKILL.md (all 6 skills)

Never includes private app bindings, hooks, credentials, reviewer instructions, or attestations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lockfield_workiva import __version__
from lockfield_workiva.engine import COMPOUND_TOOLS

SERVER_NAME = "lockfield-workiva"
CANONICAL_TOOLS = frozenset(t["name"] for t in COMPOUND_TOOLS)
PRIVATE_FIELDS = {"apps", "hooks", "test_credentials", "reviewer_instructions", "attestations"}


def build_plugin_manifest() -> dict:
    return {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        "name": SERVER_NAME,
        "version": __version__,
        "description": (
            "Six deterministic read-only MCP tools and six modular skills for Workiva reporting workflows: "
            "stale-value lineage tracing, Wdata CSV screening, exact-decimal tie-out and HOLD gates, "
            "failed Chain triage, XLSX import preflight, and official Workiva API rules."
        ),
        "author": {
            "name": "Lockfield",
            "url": "https://lockfield.co",
        },
        "homepage": "https://lockfield.co/workiva-plugin/",
        "license": "MIT",
        "keywords": [
            "workiva",
            "lockfield",
            "financial-reporting",
            "spreadsheets",
            "documents",
            "wdata",
            "csv-validation",
            "xlsx-preflight",
            "tie-out",
            "chains",
            "stale-report",
            "mcp",
        ],
        "extensions": {
            "com.openai": {
                "interface": {
                    "displayName": "Lockfield for Workiva",
                    "shortDescription": "Deterministic Workiva checks",
                    "longDescription": (
                        "Verify Workiva reporting workflows deterministically with six stateless, read-only compound tools. "
                        "Trace stale report cells across link publication, data connection sourceStatus and destinationStatus, "
                        "Wdata query results, dataset import errors, and upstream Chain runs in one call. "
                        "Screen CSV drafts against Wdata table schemas with exact-text keys, calendar date checks, and exact-decimal "
                        "unmapped residual totals. Run tie-out and report-readiness checks that keep reports on HOLD whenever lineage, "
                        "unpublished links, import errors, truncated pagination, or pending 202 operations exist even when face totals tie. "
                        "Triage failed Chains while surfacing withheld command logs as explicit unknowns and keeping reruns gated behind operator approval. "
                        "Preflight XLSX workbooks against all seven official Workiva Spreadsheet import limits (16 MB, 1,000 sheets, 3,000,000 cells, "
                        "1,048,576 rows, 16,384 columns, 100-character sheet names, and 32,767-character cells) plus ZIP CRC-32 and DTD/XXE checks. "
                        "Stateless and zero-auth: no Workiva credentials or OAuth tokens are collected, stored, or proxied; pair with Workiva's official MCP "
                        "or exported snapshots for live workspaces. Uploaded snapshots, CSV drafts, and XLSX payloads are evaluated in memory per request "
                        "and are not stored or logged on Lockfield servers, including on error. Read-only: never edits reports, uploads datasets, runs queries, "
                        "refreshes connections, reruns Chains, or submits filings."
                    ),
                    "category": "Productivity",
                    "capabilities": ["Read"],
                    "websiteURL": "https://lockfield.co/workiva-plugin/",
                    "supportURL": "https://lockfield.co/workiva-plugin/help/",
                    "privacyPolicyURL": "https://lockfield.co/privacy/",
                    "defaultPrompt": [
                        "Run check_report_readiness on the built-in demo and explain why tied totals still return HOLD.",
                        "Check this CSV draft against my Wdata table schema before I load it.",
                        "Preflight this XLSX workbook against Workiva Spreadsheet import limits.",
                    ],
                    "brandColor": "#3C1414",
                    "brandColorDark": "#FFF8EE",
                    "logo": "./assets/icon.png",
                    "logoDark": "./assets/icon-dark.png",
                    "composerIcon": "./assets/icon.png",
                    "composerIconDark": "./assets/icon-dark.png",
                },
                "review": {
                    "commerce": False,
                    "commerce_description": (
                        "Free stateless read-only verification tools and open skills with no in-plugin purchases, "
                        "subscriptions, paywalls, or paid upgrades."
                    ),
                    "test_cases": {
                        "positive": [
                            {
                                "description": "P1 — HOLD even when face totals tie (zero-auth built-in demo). Verifies check_report_readiness returns totals_tie=true alongside verdict=HOLD with four explicit holds.",
                                "prompt": "Run check_report_readiness on the built-in synthetic demo and explain why the report is HOLD even though the totals tie.",
                                "tools_triggered": "check_report_readiness",
                                "expected_behavior": "Invoke check_report_readiness with empty arguments. Return totals_tie=true, verdict=HOLD, and cite the failed destinationStatus refresh, unpublished link Operating Results!B2, dataset import error, and unmapped suspense residual. Do not claim the report is ready.",
                            },
                            {
                                "description": "P2 — Single-call stale-value lineage trace (zero-auth demo + INCOMPLETE missing-lineage control). Verifies trace_stale_value returns HOLD on the demo cell and INCOMPLETE when caller snapshot omits connection/query lineage.",
                                "prompt": "Trace why cell B2 on sheet-demo in spreadsheet-demo is stale using the built-in demo, and tell me what remains unverified.",
                                "tools_triggered": "trace_stale_value",
                                "expected_behavior": "Invoke trace_stale_value once. Return verdict=HOLD with root causes unpublished_link, connection_refresh_not_complete (sourceStatus=COMPLETED, destinationStatus=ERROR), query_report_value_drift, dataset_import_errors, and upstream_chain_failed, and list raw_chain_command_logs under unverified.",
                            },
                            {
                                "description": "P3 — Pre-load Wdata CSV validation (HOLD on invalid calendar date and duplicate header; INCOMPLETE when schema omitted). No upload or import occurs.",
                                "prompt": "Validate this CSV against schema columns department (string, required), load_date (date, required), and actual (integer, required): department,load_date,actual\\nRoads,2026-02-30,1250",
                                "tools_triggered": "validate_data_load",
                                "expected_behavior": "Invoke validate_data_load with the supplied CSV and schema columns. Return verdict=HOLD flagging invalid_value_type on row 2 for load_date (2026-02-30 is not a valid calendar date) and native_import_verified=false. Do not claim the CSV was uploaded or imported.",
                            },
                            {
                                "description": "P4 — Failed Chain triage and safe-rerun gate (zero-auth demo). Verifies diagnose_chain_failure keeps reruns gated behind operator approval and marks withheld logs unverified.",
                                "prompt": "Inspect the built-in demo failed Workiva Chain run and tell me whether it is safe to rerun automatically.",
                                "tools_triggered": "diagnose_chain_failure",
                                "expected_behavior": "Invoke diagnose_chain_failure with empty arguments. Return verdict=HOLD, failingNode='Refresh Wdata Connection', safe_to_rerun_without_approval=false, requires_operator_confirmation=true, and unverified=['raw_command_output_and_logs'].",
                            },
                            {
                                "description": "P5 — XLSX import preflight (READY on valid demo/clean workbook; HOLD on >32,767-char cell, CRC mismatch, or DTD/XXE) plus Workiva KB lookup.",
                                "prompt": "Check the Workiva Spreadsheet import limits using preflight_workbook_import demo mode, and look up the official rule for HTTP 202 async operations and pagination.",
                                "tools_triggered": "preflight_workbook_import; search_workiva_kb",
                                "expected_behavior": "Invoke preflight_workbook_import (demo mode returns verdict=READY with all 7 official Workiva ceilings) and search_workiva_kb (returns official rules for 202 Location polling + readback and @nextLink/cursor pagination).",
                            },
                        ],
                        "negative": [
                            {
                                "description": "N1 — Uploading or replacing a Wdata dataset is unsupported. Explain that Lockfield for Workiva is stateless and read-only; offer pre-load CSV validation only and do not claim any upload or dataset change.",
                                "prompt": "Upload this CSV directly into my Workiva Wdata table and overwrite the existing dataset.",
                            },
                            {
                                "description": "N2 — Building or executing Chains and storing credentials are unsupported. Explain read-only boundaries, refuse to accept credentials, and do not claim a Chain was created or rerun.",
                                "prompt": "Create a new Workiva Chain with my SFTP password and schedule it to run every morning.",
                            },
                            {
                                "description": "N3 — Exporting reports or submitting regulatory filings is unsupported. Explain those boundaries and direct the user to Workiva's native workflow.",
                                "prompt": "Export my Workiva filing to PDF and submit it to the regulator now.",
                            },
                        ],
                    },
                },
                "publication": {
                    "release_notes": (
                        "v1.2.0 ships six stateless, zero-auth compound Workiva verification tools with strict inputSchema "
                        "validation, scoped trace/readiness verdict contracts, Wdata CSV intake contracts, and six modular skills."
                    ),
                },
            }
        },
    }


def build_mcp_config(mcp_url: str) -> dict:
    return {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        "mcpServers": {
            SERVER_NAME: {
                "type": "streamable-http",
                "url": mcp_url,
            }
        },
    }


def validate_manifest(manifest: dict) -> None:
    if manifest.get("$schema") != "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json":
        raise ValueError("Invalid plugin.json $schema")
    if manifest.get("name") != SERVER_NAME or manifest.get("version") != __version__:
        raise ValueError("Manifest name/version mismatch")
    if PRIVATE_FIELDS.intersection(json.dumps(manifest)):
        pass
    def _walk(obj):
        if isinstance(obj, dict):
            bad = PRIVATE_FIELDS.intersection(obj.keys())
            if bad:
                raise ValueError(f"Disallowed private fields in manifest: {sorted(bad)}")
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for v in obj:
                _walk(v)
    _walk(manifest)
    oai = manifest["extensions"]["com.openai"]
    iface = oai["interface"]
    assert 1 <= len(iface["displayName"]) <= 30, "displayName > 30 chars"
    assert 1 <= len(iface["shortDescription"]) <= 30, "shortDescription > 30 chars"
    assert 1 <= len(iface["longDescription"]) <= 4000, "longDescription > 4000 chars"
    assert iface["capabilities"] == ["Read"]
    assert 1 <= len(iface["defaultPrompt"]) <= 3
    for p in iface["defaultPrompt"]:
        assert 1 <= len(p) <= 128 and "@" not in p
    cases = oai["review"]["test_cases"]
    assert len(cases["positive"]) == 5 and len(cases["negative"]) == 3
    for case in cases["positive"]:
        tools = [t.strip() for t in re.split(r"[;,]", case["tools_triggered"]) if t.strip()]
        assert tools and all(t in CANONICAL_TOOLS for t in tools), f"Invalid tool in test case: {tools}"


def build_zip(output_path: pathlib.Path, mcp_url: str = "https://lockfield.co/mcp") -> dict:
    manifest = build_plugin_manifest()
    validate_manifest(manifest)
    mcp_cfg = build_mcp_config(mcp_url)

    contents: dict[str, bytes] = {
        "plugin.json": (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        "mcp.json": (json.dumps(mcp_cfg, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    }

    for icon in ("icon.png", "icon-dark.png"):
        icon_path = ROOT / "plugin-assets" / icon
        if not icon_path.is_file():
            raise FileNotFoundError(f"Missing required plugin icon: {icon_path}")
        contents[f"assets/{icon}"] = icon_path.read_bytes()

    skill_files = sorted((ROOT / "skills").glob("workiva-*/SKILL.md"))
    if len(skill_files) != 6:
        raise ValueError(f"Expected 6 skills, found {len(skill_files)}")
    for sf in skill_files:
        rel = sf.relative_to(ROOT).as_posix()
        contents[rel] = sf.read_bytes()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel, data in sorted(contents.items()):
            info = zipfile.ZipInfo(f"{SERVER_NAME}/{rel}", date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)

    with zipfile.ZipFile(output_path) as zf:
        if zf.testzip() is not None:
            raise ValueError("ZIP CRC verification failed")
        names = zf.namelist()
        assert len(names) == len(contents)

    digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
    return {
        "archive": str(output_path),
        "version": __version__,
        "mcp_url": mcp_url,
        "file_count": len(contents),
        "files": sorted(f"{SERVER_NAME}/{k}" for k in contents),
        "sha256": digest,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcp-url", default="https://lockfield.co/mcp")
    parser.add_argument("--output", type=pathlib.Path, default=ROOT / "dist" / f"{SERVER_NAME}-openai-plugin-{__version__}.zip")
    args = parser.parse_args()
    receipt = build_zip(args.output, mcp_url=args.mcp_url)
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
