"""Public setup information and MCP workflow prompts."""

import base64
import json
from typing import TypedDict
from urllib.parse import quote

from . import __version__
from .engine import COMPOUND_TOOLS

SITE = "https://lockfield.co"
ENDPOINT = f"{SITE}/mcp"
REPOSITORY = "dbett4/lockfield-workiva"
SOURCE = f"https://github.com/{REPOSITORY}"
DESCRIPTION = (
    "Find stale Workiva figures, check data and Excel files before import, "
    "and see what is holding up a report or Chain."
)
INSTRUCTIONS = (
    "Lockfield for Workiva is free and read-only. It checks the snapshots, CSV text, "
    "and Excel workbooks you supply and requires no Workiva login. Use Workiva's official "
    "MCP with your authorized account to retrieve live workspace evidence, then pass the "
    "relevant evidence to Lockfield for review. READY means the checks in scope passed. "
    "HOLD means the evidence shows a problem to address. INCOMPLETE means more evidence "
    "is needed to reach a conclusion. Say what was checked, what needs attention, and what "
    "the reviewer should verify next."
)


class WorkflowPrompt(TypedDict):
    description: str
    context_description: str
    message: str


WORKFLOW_PROMPTS: dict[str, WorkflowPrompt] = {
    "why-is-my-report-stale": {
        "description": "Find out why a linked figure has stopped updating.",
        "context_description": "The report, sheet, cell, and reporting period you expected.",
        "message": (
            "Run trace_stale_value with the spreadsheet, sheet, cell, and available workspace snapshot. "
            "Include the expected reporting period or source range when you have it. Ask for missing "
            "evidence needed to identify the figure. Explain which link, data refresh, or source record "
            "accounts for the stale figure, and what still needs checking."
        ),
    },
    "check-wdata-csv": {
        "description": "Catch row, key, and mapping problems before loading a CSV into Wdata.",
        "context_description": "The target table, file, key columns, or totals to check.",
        "message": (
            "Run validate_data_load with the CSV text, target Wdata column definitions, and any supplied "
            "key or mapping rules. Ask for the file and table definitions if they are missing. Explain "
            "which rows need correction, how the totals reconcile, and which amounts remain unmapped."
        ),
    },
    "check-close-readiness": {
        "description": "Review the tie-outs and other evidence needed before report sign-off.",
        "context_description": "The report, close period, supporting schedules, or sign-off checks.",
        "message": (
            "Run check_report_readiness with the reported amounts, supporting schedules, and any "
            "available evidence for links, reconciliations, exports, controls, and approvals. Ask for "
            "the report and supporting amounts if they are missing. State which figures tie, what blocks "
            "review or release, and what evidence is still needed. Name the scope of the checks."
        ),
    },
    "triage-failed-chain": {
        "description": "Identify a failed Chain step and what to confirm before retrying.",
        "context_description": "The Chain, environment, run details, or error message.",
        "message": (
            "Run diagnose_chain_failure with the Chain and environment identifiers, the available "
            "workspace snapshot, and any operator evidence. Ask for the run and environment if they "
            "are missing. Explain what failed, which logs or settings to check, and what the operator "
            "needs to confirm before retrying. Leave the rerun to the operator."
        ),
    },
    "preflight-excel-import": {
        "description": "Check an Excel file for problems before uploading it to Workiva Spreadsheets.",
        "context_description": "The workbook to check and any sheets of particular concern.",
        "message": (
            "Run preflight_workbook_import with the supplied Excel workbook. Use file_path for a "
            "local file or xlsx_base64 for the hosted server. Ask for the workbook if "
            "it is missing. Explain any size, sheet, cell, or file-structure blockers and name the "
            "formulas or layout the reviewer should verify after import."
        ),
    },
    "workiva-quick-demo": {
        "description": "Try the six checks using built-in sample data and a public Workiva help topic.",
        "context_description": "A reporting problem you want the demo to focus on.",
        "message": (
            "Use the built-in example data. Run trace_stale_value, validate_data_load, "
            "check_report_readiness, and diagnose_chain_failure with empty arguments. Run "
            "preflight_workbook_import with use_demo_sample set to true and search_workiva_kb "
            "with the query 'Workiva connection refresh status'. Summarize each finding in plain "
            "reporting terms and explain why tied totals can still leave the sample report on hold."
        ),
    },
}

DISCOVERY = {
    "name": "Lockfield for Workiva",
    "version": __version__,
    "description": DESCRIPTION,
    "endpoint": ENDPOINT,
    "transport": "streamable-http",
    "homepage": f"{SITE}/workiva-plugin/",
    "documentation": f"{SITE}/workiva-plugin/help/",
    "quickstart": f"{SITE}/workiva-plugin/help/#quickstart",
    "privacy_policy": f"{SITE}/privacy/",
    "privacyPolicy": f"{SITE}/privacy/",
    "health": f"{SITE}/health",
    "auth": "none",
    "stateless": True,
    "repository": SOURCE,
    "verification": {
        "tool": "check_report_readiness",
        "arguments": {},
        "expectedVerdict": "HOLD",
    },
    "install": {
        "claude_code": {
            "mcp": f"claude mcp add --transport http lockfield {ENDPOINT}",
            "plugin": [
                f"/plugin marketplace add {REPOSITORY}",
                "/plugin install lockfield-workiva@lockfield",
            ],
        },
        "codex": {
            "mcp": f"codex mcp add lockfield --url {ENDPOINT}",
            "plugin": [
                f"codex plugin marketplace add {REPOSITORY}",
                "codex plugin add lockfield-workiva@lockfield",
            ],
        },
        "cursor": "cursor://anysphere.cursor-deeplink/mcp/install?name=lockfield&config="
        + quote(base64.b64encode(json.dumps({"url": ENDPOINT}, separators=(",", ":")).encode()).decode(), safe=""),
        "vscode": "vscode:mcp/install?"
        + quote(json.dumps({"name": "lockfield", "type": "http", "url": ENDPOINT}, separators=(",", ":")), safe=""),
        "skills": [f"npx skills add {SOURCE}", f"gh skill install {REPOSITORY}"],
    },
    "tools": [tool["name"] for tool in COMPOUND_TOOLS],
    "prompts": list(WORKFLOW_PROMPTS),
    "downloads": {
        "package": f"{SITE}/downloads/lockfield-workiva-v1.tar.gz",
        "skills": f"{SITE}/downloads/lockfield-workiva-skills-v1.tar.gz",
        "plugin_zip": f"{SITE}/downloads/lockfield-workiva-plugin-v1.zip",
    },
}
