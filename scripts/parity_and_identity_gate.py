#!/usr/bin/env python3
"""Release identity, version consistency, Python<->Worker schema/KB parity, and read-only skill drift gate."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lockfield_workiva import __version__
from lockfield_workiva.engine import COMPOUND_TOOLS
from lockfield_workiva.kb_data import KB_ENTRIES
from lockfield_workiva.public_metadata import DISCOVERY


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_worker_meta() -> dict:
    worker_src = ROOT / "worker" / "src" / "index.mjs"
    script = f"""
import * as wk from {json.dumps(worker_src.as_uri())};
const listReq = new Request("https://lockfield.co/mcp", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json" }},
  body: JSON.stringify({{ jsonrpc: "2.0", id: 1, method: "tools/list", params: {{}} }}),
}});
const kbReq = new Request("https://lockfield.co/mcp", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json" }},
  body: JSON.stringify({{ jsonrpc: "2.0", id: 2, method: "tools/call", params: {{ name: "search_workiva_kb", arguments: {{ query: "workiva", limit: 12 }} }} }}),
}});
const listJson = await (await wk.handleRequest(listReq)).json();
const kbJson = await (await wk.handleRequest(kbReq)).json();
console.log(JSON.stringify({{
  version: wk.VERSION,
  tools: listJson.result.tools,
  total_kb_entries: kbJson.result.structuredContent.total_kb_entries,
}}));
"""
    return json.loads(subprocess.check_output(["node", "--input-type=module", "-e", script], text=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-installed-skills",
        type=pathlib.Path,
        default=None,
        help="Optional read-only directory to check installed workiva-*/SKILL.md hashes against repo skills/.",
    )
    args = parser.parse_args()

    errors: list[str] = []

    # 1. Version parity checks
    py_ver = __version__
    pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m_py = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.M)
    if not m_py or m_py.group(1) != py_ver:
        errors.append(f"pyproject.toml version mismatch vs __init__.py ({py_ver})")

    wk_pkg = json.loads((ROOT / "worker" / "package.json").read_text(encoding="utf-8"))
    if wk_pkg.get("version") != py_ver:
        errors.append(f"worker/package.json version {wk_pkg.get('version')!r} != {py_ver!r}")

    claude_plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    if claude_plugin.get("version") != py_ver:
        errors.append("Claude plugin version differs from the package version")
    claude_mcp = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
    if claude_mcp["mcpServers"].get("lockfield") != {"type": "http", "url": DISCOVERY["endpoint"]}:
        errors.append("Claude plugin MCP configuration differs from the public endpoint")
    installer = (ROOT / "scripts" / "install_skills.sh").read_text(encoding="utf-8")
    if f"Lockfield for Workiva {py_ver}\n" not in installer:
        errors.append("Skill installer version differs from the package version")

    wk_meta = _load_worker_meta()
    if wk_meta["version"] != py_ver:
        errors.append(f"worker/src/index.mjs VERSION {wk_meta['version']!r} != {py_ver!r}")

    # Check for stale edition strings in runtime/docs headers
    stale_targets = [
        ROOT / "README.md",
        ROOT / "src" / "lockfield_workiva" / "engine.py",
        ROOT / "src" / "lockfield_workiva" / "mcp_server.py",
        ROOT / "src" / "lockfield_workiva" / "cli.py",
        ROOT / "worker" / "src" / "index.mjs",
        ROOT / "scripts" / "install_skills.sh",
        ROOT / "tests" / "test_engine_and_mcp.py",
    ]
    stale_pattern = r"(?:Lockfield for Workiva|Why|Lockfield|agent tools).*?\bv?1\.[012]\.0\b"
    for path in stale_targets:
        text = path.read_text(encoding="utf-8")
        if re.search(stale_pattern, text):
            errors.append(f"Stale edition version header remains in {path.relative_to(ROOT)}")

    # 2. Tool & schema & KB parity
    wk_tools = wk_meta["tools"]
    if [t["name"] for t in COMPOUND_TOOLS] != [t["name"] for t in wk_tools]:
        errors.append("Python vs Worker tool names differ")
    for py_t, wk_t in zip(COMPOUND_TOOLS, wk_tools):
        for field in ("title", "description", "annotations"):
            if py_t[field] != wk_t[field]:
                errors.append(f"Python vs Worker {field} mismatch on {py_t['name']}")
        py_schema = json.loads(json.dumps(py_t["inputSchema"]))
        wk_schema = wk_t["inputSchema"]
        if py_t["name"] == "preflight_workbook_import":
            py_schema["properties"].pop("file_path", None)
        if py_schema != wk_schema:
            errors.append(f"Full inputSchema mismatch on {py_t['name']}")
        for prop_name, prop_spec in wk_schema.get("properties", {}).items():
            if prop_spec.get("type") == "array" and "items" not in prop_spec:
                errors.append(f"Worker schema array {py_t['name']}.{prop_name} missing items")

    if wk_meta["total_kb_entries"] != len(KB_ENTRIES):
        errors.append(f"KB count mismatch: python={len(KB_ENTRIES)} worker={wk_meta['total_kb_entries']}")

    # 3. Skills SHA-256 inventory
    skill_hashes: dict[str, str] = {}
    for sm in sorted((ROOT / "skills").glob("*/SKILL.md")):
        skill_hashes[sm.parent.name] = _sha256(sm)

    # 4. Optional read-only installed-skill drift receipt (never mutates installed skills)
    installed_receipt: dict[str, dict[str, str | None]] | None = None
    if args.check_installed_skills is not None:
        dest = args.check_installed_skills.expanduser()
        installed_receipt = {}
        for sname, expected_sha in skill_hashes.items():
            inst = dest / sname / "SKILL.md"
            if not inst.is_file():
                installed_receipt[sname] = {"status": "missing", "repo_sha256": expected_sha, "installed_sha256": None}
            else:
                inst_sha = _sha256(inst)
                installed_receipt[sname] = {
                    "status": "match" if inst_sha == expected_sha else "drift_detected",
                    "repo_sha256": expected_sha,
                    "installed_sha256": inst_sha,
                }

    report = {
        "status": "FAIL" if errors else "PASS",
        "version": py_ver,
        "kb_entries": len(KB_ENTRIES),
        "skill_sha256": skill_hashes,
        "installed_skills_receipt": installed_receipt,
        "errors": errors,
    }
    print(json.dumps(report, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
