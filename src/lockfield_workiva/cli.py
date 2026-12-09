"""Plug-and-play CLI for Lockfield for Workiva 1.3.0."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .engine import COMPOUND_TOOLS, dispatch_tool
from .mcp_server import main as mcp_main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lockfield-workiva", description="Deterministic Workiva agent tools (1.3.0)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("version", help="Print package version")
    sub.add_parser("tools", help="List the 6 compound tools")
    sub.add_parser("demo", help="Run all 6 compound tools in zero-credential demo mode (< 1s)")

    p_run = sub.add_parser("run", help="Run one compound tool with JSON arguments")
    p_run.add_argument("tool", choices=[t["name"] for t in COMPOUND_TOOLS])
    p_run.add_argument("--args", default="{}", help="JSON object of tool arguments")

    p_mcp = sub.add_parser("mcp", help="Start the MCP server (stdio default, or --http)")
    p_mcp.add_argument("--http", action="store_true")
    p_mcp.add_argument("--host", default="127.0.0.1")
    p_mcp.add_argument("--port", type=int, default=8787)

    args = parser.parse_args(argv)
    if args.cmd == "version":
        print(__version__)
        return 0
    if args.cmd == "tools":
        print(json.dumps([{"name": t["name"], "description": t["description"]} for t in COMPOUND_TOOLS], indent=2))
        return 0
    if args.cmd == "demo":
        summary = {
            "trace_stale_value": dispatch_tool("trace_stale_value", {}),
            "validate_data_load": dispatch_tool("validate_data_load", {}),
            "check_report_readiness": dispatch_tool("check_report_readiness", {}),
            "diagnose_chain_failure": dispatch_tool("diagnose_chain_failure", {}),
            "preflight_workbook_import": dispatch_tool("preflight_workbook_import", {"use_demo_sample": True}),
            "search_workiva_kb": dispatch_tool("search_workiva_kb", {"query": "202 async pagination 429"}),
        }
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.cmd == "run":
        payload = json.loads(args.args)
        print(json.dumps(dispatch_tool(args.tool, payload), indent=2, sort_keys=True))
        return 0
    if args.cmd == "mcp":
        mcp_args = (["--http", "--host", args.host, "--port", str(args.port)] if args.http else [])
        return mcp_main(mcp_args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
