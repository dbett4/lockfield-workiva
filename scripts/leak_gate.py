#!/usr/bin/env python3
"""Check public package files for private data and validate the skill format."""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Patterns that must NEVER appear in public Lockfield deliverables.
FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_client_name", re.compile(r"\b(scottsdale|rctc|prince\s+george|san\s+bernardino|bradenton|cyon)\b", re.I)),
    ("private_org_or_host", re.compile(r"\b(lslcpas|lsl-account|davgent|dbett4@|davbettner@|QWNjb3VudB)\b", re.I)),
    ("personal_workspace_or_host", re.compile(r"org-dave-s-workspace|dbett4\.workers\.dev", re.I)),
    ("local_user_path", re.compile(r"(/home/dave/|/Users/davebettner/|/srv/agentops/)")),
    ("private_forge_or_internal", re.compile(r"\b(agent-stack-doctor|hermes-enterprise|paperclip|capy-dock)\b", re.I)),
    ("secret_literal", re.compile(r"(AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|Bearer\s+eyJ[A-Za-z0-9_.-]+)")),
    ("oauth_proxy_endpoint", re.compile(r"(/oauth/authorize|/oauth/token|workiva_oauth_proxy)", re.I)),
]

TEXT_EXTS = {".py", ".mjs", ".js", ".ts", ".md", ".json", ".toml", ".sh", ".yaml", ".yml", ".txt"}
SKIP_FILES = {"leak_gate.py"}


def main() -> int:
    errors: list[str] = []
    scanned = 0

    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        if any(part in {".git", ".pytest_cache", "__pycache__", ".venv", "node_modules"} for part in path.parts):
            continue
        if path.name in SKIP_FILES or path.suffix.lower() not in TEXT_EXTS:
            continue
        scanned += 1
        rel = path.relative_to(ROOT)
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pat in FORBIDDEN_PATTERNS:
            for match in pat.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                errors.append(f"{rel}:{line_no}: forbidden {label} ({match.group(0)!r})")

    # Enforce skill pack constraints: exactly 6 skills, valid frontmatter, <= 120 lines each
    skill_files = sorted((ROOT / "skills").glob("*/SKILL.md"))
    if len(skill_files) != 6:
        errors.append(f"skills/: expected 6 SKILL.md files, found {len(skill_files)}")
    for sm in skill_files:
        text = sm.read_text(encoding="utf-8")
        lines = text.splitlines()
        if len(lines) > 120:
            errors.append(f"{sm.relative_to(ROOT)}: {len(lines)} lines exceeds 120-line budget")
        fm = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if not fm:
            errors.append(f"{sm.relative_to(ROOT)}: missing YAML frontmatter")
            continue
        if not re.search(r"^name:\s*\S", fm.group(1), re.M):
            errors.append(f"{sm.relative_to(ROOT)}: missing frontmatter name")
        if not re.search(r"^description:\s*\S", fm.group(1), re.M):
            errors.append(f"{sm.relative_to(ROOT)}: missing frontmatter description")

    if errors:
        print(f"FAIL leak_gate scanned={scanned} errors={len(errors)}")
        for e in errors:
            print("  -", e)
        return 1
    print(f"PASS leak_gate scanned={scanned} skills={len(skill_files)} errors=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
