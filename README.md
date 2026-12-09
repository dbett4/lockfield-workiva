# Lockfield for Workiva 1.3.0

Find out why a Workiva figure is stale, catch data problems before upload, and see what still needs proof before a report goes to review.

- **Stale figures.** Follow report links, data connections, Wdata queries, datasets, and Chains to see where an update stopped.
- **Wdata CSVs.** Find invalid rows, duplicate keys, and unmapped amounts before loading a file.
- **Report readiness.** Tie reported figures to supporting schedules and see which source checks, exports, controls, or approvals still need attention.
- **Failed Chains.** Identify the failing step and see what the operator needs to verify before retrying.
- **Excel imports.** Check workbook structure and Workiva's size, sheet, row, column, and cell limits before import.
- **Workiva help.** Find official guidance and recovery steps for Workiva errors, limits, and unexpected results.

Lockfield is free and read-only. It needs no Workiva login and makes no changes to your workspace. The hosted server checks what you send in memory and keeps no copy of your files or snapshots. Use the local CLI or local MCP server if data should stay on your machine, and review your MCP client's data policy before sharing workspace evidence. [Lockfield privacy policy](https://lockfield.co/privacy/)

## Connect to the hosted MCP

The stateless Streamable HTTP endpoint is `https://lockfield.co/mcp`. Set authentication to **None**.

### Claude Code

```sh
claude mcp add --transport http lockfield https://lockfield.co/mcp
```

### Codex

```sh
codex mcp add lockfield --url https://lockfield.co/mcp
```

### Cursor and VS Code

[Add to Cursor](https://cursor.com/install-mcp?name=lockfield&config=eyJ1cmwiOiJodHRwczovL2xvY2tmaWVsZC5jby9tY3AifQ%3D%3D) · [Add to VS Code](https://insiders.vscode.dev/redirect/mcp/install?name=lockfield&config=%7B%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Flockfield.co%2Fmcp%22%7D)

For manual Cursor setup, add this entry to your `mcp.json`:

```json
{
  "mcpServers": {
    "lockfield": { "url": "https://lockfield.co/mcp" }
  }
}
```

### Other MCP clients

Paste the endpoint into your client's remote MCP setup. This works with custom connectors in Claude Desktop and ChatGPT when enabled for your account, and with Antigravity's MCP server settings. Use the included [Agent Plugins MCP config](mcp.json) for clients that support that format.

After connecting, ask your agent:

> Run Lockfield's check_report_readiness on its built-in demo and explain why it returns HOLD.

The demo returns `HOLD` even though the totals tie. The response identifies the unresolved reporting checks.

## Install the plugin

| Agent | Install |
| --- | --- |
| Codex | Run `codex plugin marketplace add dbett4/lockfield-workiva`, then `codex plugin add lockfield-workiva@lockfield`. Start a new session. |
| Claude Code | Run `/plugin marketplace add dbett4/lockfield-workiva`, then `/plugin install lockfield-workiva@lockfield`. |
| VS Code / GitHub Copilot | Enable `chat.plugins.enabled`, run **Chat: Install Plugin From Source**, and enter `https://github.com/dbett4/lockfield-workiva`. |
| Cursor | In **Settings → Rules → Add Rule → Remote Rule (GitHub)**, enter `dbett4/lockfield-workiva` for the guidance. Use **Add to Cursor** above to connect MCP. |
| Antigravity | Run `agy plugin install https://github.com/dbett4/lockfield-workiva` or install from the repository URL in the plugin manager. |

Codex expects a marketplace authentication policy of `ON_INSTALL` or `ON_USE`. This marketplace uses `ON_INSTALL` and the Lockfield MCP server requires no credentials.

## Install the skills only

```sh
npx skills add https://github.com/dbett4/lockfield-workiva
gh skill install dbett4/lockfield-workiva
```

| Skill | Use it for |
| --- | --- |
| [`workiva-trace-stale-value`](skills/workiva-trace-stale-value/SKILL.md) | Trace why a report value failed to update. |
| [`workiva-validate-data-load`](skills/workiva-validate-data-load/SKILL.md) | Screen a Wdata CSV for schema, key, and mapping issues. |
| [`workiva-report-readiness`](skills/workiva-report-readiness/SKILL.md) | Verify tie-outs, refresh state, and link publication before review. |
| [`workiva-diagnose-chain`](skills/workiva-diagnose-chain/SKILL.md) | Find the failed Chain command and confirm its environment. |
| [`workiva-preflight-import`](skills/workiva-preflight-import/SKILL.md) | Check an XLSX before importing it into Workiva. |
| [`workiva-kb-and-recovery`](skills/workiva-kb-and-recovery/SKILL.md) | Look up Workiva API behavior and recovery steps. |

## Start a workflow

Choose a workflow in a client that lists MCP prompts. Each accepts optional context, such as the cell, close period, or error message. If your client only lists tools, paste the request from the second column into chat.

| MCP prompt | What to ask |
| --- | --- |
| `why-is-my-report-stale` | Find out why the operating report still shows last month's amount. |
| `check-wdata-csv` | Check this CSV for duplicate keys and unmapped accounts before I load it into Wdata. |
| `check-close-readiness` | Tie the report to these schedules and tell me what still needs review before sign-off. |
| `triage-failed-chain` | Identify the failed Chain step and tell me what to confirm before retrying. |
| `preflight-excel-import` | Check whether this Excel workbook fits Workiva's import limits. |
| `workiva-quick-demo` | Show me why the sample report is on hold even though the totals tie. |

**READY** means the checks in scope passed. **HOLD** means there is a problem to address. **INCOMPLETE** means more evidence is needed. For a live report, use Workiva's official MCP with your authorized account to gather relevant workspace evidence. Pass the snapshot, CSV, or workbook to Lockfield for review. A tie-out checks the amounts in scope. Confirm the links, controls, and exported report before sign-off.

## Run on your machine

Use Python 3.11 or later. Run these commands in the extracted full package folder, or replace `.` on the install line with the full package download URL.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/lockfield-workiva demo
.venv/bin/lockfield-workiva run preflight_workbook_import --args '{"file_path":"./report.xlsx"}'
```

Use `.venv/bin/lockfield-workiva-mcp` as the command for a local stdio MCP server. Set an absolute path in your client's configuration. The hosted server accepts Excel file bytes as base64. If the hosted scan reaches its limit, run the local check on the original file.

## Tests

```sh
python3 scripts/leak_gate.py
python3 scripts/eval_suite.py
python3 scripts/parity_and_identity_gate.py
PYTHONPATH=src python3 -m pytest -q tests
node --test worker/test/worker.test.mjs
```

[Docs and downloads](https://lockfield.co/workiva-plugin/) · [Setup help](https://lockfield.co/workiva-plugin/help/) · [Discovery metadata](https://lockfield.co/.well-known/mcp.json) · [Privacy](https://lockfield.co/privacy/)

Workiva is a trademark of Workiva Inc. Lockfield is independent.
