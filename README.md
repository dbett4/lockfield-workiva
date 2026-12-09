# Lockfield for Workiva

Six read-only MCP tools and six agent skills for Workiva reporting checks. Run exact-decimal tie-outs, trace stale values, screen CSV loads, investigate failed Chains, and preflight XLSX imports. Version 1.2.0 · MIT.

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

These repository-based instructions assume this repository is published at `dbett4/lockfield-workiva`. The hosted MCP setup above is available now.

| Agent | Install |
| --- | --- |
| Codex | Run `codex plugin marketplace add dbett4/lockfield-workiva`, then `codex plugin add lockfield-workiva@lockfield`. Start a new session. |
| Claude Code | Run `/plugin marketplace add dbett4/lockfield-workiva`, then `/plugin install lockfield-workiva@lockfield`. |
| VS Code / GitHub Copilot | Enable `chat.plugins.enabled`, run **Chat: Install Plugin From Source**, and enter `https://github.com/dbett4/lockfield-workiva`. |
| Cursor | In **Settings → Rules → Add Rule → Remote Rule (GitHub)**, enter `dbett4/lockfield-workiva` for the guidance. Use **Add to Cursor** above to connect MCP. |
| Antigravity | Run `agy plugin install https://github.com/dbett4/lockfield-workiva` or install from the repository URL in the plugin manager. |

Codex expects a marketplace authentication policy of `ON_INSTALL` or `ON_USE`. This marketplace uses `ON_INSTALL` and the Lockfield MCP server requires no credentials.

If publishing under `lockfield/skills`, replace `dbett4/lockfield-workiva` with `lockfield/skills` in this README and in `plugin.json`, `.claude-plugin/{marketplace,plugin}.json`, `.codex-plugin/plugin.json`, `.agents/plugins/marketplace.json`, and `.antigravity-plugin/plugin.json`. Keep the `.git` suffix on the Codex marketplace source URL. The plugin name and marketplace name stay `lockfield-workiva` and `lockfield`.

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

## MCP tools

| Tool | What it checks |
| --- | --- |
| `trace_stale_value` | Link publication, refresh status, query results, dataset errors, and Chain runs behind a cell. |
| `validate_data_load` | Wdata CSV schema, exact-text keys, exact-decimal totals, and mapping residuals. |
| `check_report_readiness` | Tie-outs, stale values, unpublished links, residuals, pagination, and pending operations. |
| `diagnose_chain_failure` | Chain environment binding, latest failure, failing node, and unavailable logs. |
| `preflight_workbook_import` | Workbook import limits, ZIP integrity, SpreadsheetML structure, and unsafe XML. |
| `search_workiva_kb` | Public Workiva API rules and recovery steps. |

Use Workiva's official MCP server with your own permissions for live workspace access. Pass exported snapshots, CSVs, or workbooks to Lockfield for verification.

## Run offline

Use Python 3.11 or newer. The CLI and local MCP server have no runtime dependencies. Use the local CLI for streaming scans of workbooks over 250,000 cells.

```sh
pip install -e .
lockfield-workiva demo
lockfield-workiva-mcp
```

Run `lockfield-workiva mcp --http --port 8787` to serve local Streamable HTTP. Run `bash scripts/install_skills.sh claude` to copy the skills locally. The installer also supports `codex`, `cursor`, `antigravity`, `all`, or a custom directory.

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
