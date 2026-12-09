/**
 * Lockfield for Workiva 1.3.0 — Stateless Cloudflare Worker MCP (zero auth, zero deps).
 *
 * Read-only checks of evidence supplied by the caller.
 * Implements the exact 6 compound deterministic tools over MCP Streamable HTTP:
 *   POST /mcp
 *   GET  /.well-known/mcp.json
 *   GET  /health
 *
 * All tie-out and CSV totals use exact scaled BigInt arithmetic (zero IEEE-754 float drift).
 */

export const VERSION = "1.3.0";
export const PROTOCOL_VERSION = "2025-03-26";

const DECIMAL_PREC = 12n;
const SCALE_UNIT = 10n ** DECIMAL_PREC;
const SCALES = { units: 1n, thousands: 1000n, millions: 1000000n };
const NUMBER_RE = /^-?(?:\d{1,120}|\d{1,3}(?:,\d{3}){1,40})(?:\.\d{1,12})?$/;
const CSV_INTEGER_RE = /^[+-]?[0-9]+$/;
const CSV_DECIMAL_RE = /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const TIMESTAMP_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const SUPPORTED_TYPES = new Set(["string", "integer", "decimal", "boolean", "date", "timestamp"]);
const TYPE_ALIASES = { text: "string", float: "decimal", number: "decimal", int: "integer", bool: "boolean" };
const VALID_SIGN_MULTIPLIERS = new Set(["1", "+1", "-1"]);
const MAX_CSV_BYTES = 262144;
const MAX_CSV_ROWS = 2000;
const MAX_CSV_COLUMNS = 64;
const MAX_CSV_FIELD_CHARS = 8192;

function parseCsvScaledDecimal(raw) {
  const s = typeof raw === "string" ? raw : String(raw ?? "");
  if (!CSV_DECIMAL_RE.test(s) || s.length > 1024) return null;
  const neg = s.startsWith("-");
  const unsigned = (neg || s.startsWith("+")) ? s.slice(1) : s;
  const [mant, expStr] = unsigned.split(/[eE]/);
  const exp = expStr ? parseInt(expStr, 10) : 0;
  if (!Number.isFinite(exp) || Math.abs(exp) > 512) return null;
  const [intPart = "0", fracPart = ""] = mant.split(".");
  const digits = (intPart + fracPart).replace(/^0+/, "") || "0";
  if (digits.length > 512) return null;
  const decimalPos = exp - fracPart.length; // value = digits * 10^decimalPos
  const targetShift = decimalPos + Number(DECIMAL_PREC);
  let scaled;
  if (targetShift >= 0) {
    scaled = BigInt(digits) * (10n ** BigInt(targetShift));
  } else {
    const divisor = 10n ** BigInt(-targetShift);
    const val = BigInt(digits);
    if (val % divisor !== 0n) return null;
    scaled = val / divisor;
  }
  return neg ? -scaled : scaled;
}

function formatScaledCompact(scaled) {
  const neg = scaled < 0n;
  const abs = neg ? -scaled : scaled;
  const intPart = abs / SCALE_UNIT;
  const fracPart = String(abs % SCALE_UNIT).padStart(Number(DECIMAL_PREC), "0").replace(/0+$/, "");
  return `${neg ? "-" : ""}${intPart}${fracPart ? "." + fracPart : ""}`;
}

export function parseScaledDecimal(value, scale = "units") {
  if (!(scale in SCALES)) throw new Error(`unsupported scale: ${scale}`);
  if (typeof value === "boolean" || value === null || value === undefined) {
    throw new Error("missing or unsupported numeric value");
  }
  let text = String(value).trim();
  if (!text || text.startsWith("=") || text.startsWith("#")) {
    throw new Error("missing, formula, or error cell value");
  }
  if (text.startsWith("(") && text.endsWith(")")) {
    text = "-" + text.slice(1, -1).trim();
  }
  if (!NUMBER_RE.test(text)) {
    throw new Error(`malformed numeric value: ${value}`);
  }
  const clean = text.replaceAll(",", "");
  const neg = clean.startsWith("-");
  const body = neg ? clean.slice(1) : clean;
  const [intPart, fracPart = ""] = body.split(".");
  const paddedFrac = (fracPart + "0".repeat(Number(DECIMAL_PREC))).slice(0, Number(DECIMAL_PREC));
  let scaled = (BigInt(intPart) * SCALE_UNIT + BigInt(paddedFrac)) * SCALES[scale];
  if (neg) scaled = -scaled;
  return scaled;
}

function quantizeHalfUp(scaled, places = 2) {
  const drop = Number(DECIMAL_PREC) - places;
  if (drop < 0) return scaled * (10n ** BigInt(-drop));
  if (drop === 0) return scaled;
  const factor = 10n ** BigInt(drop);
  const neg = scaled < 0n;
  const abs = neg ? -scaled : scaled;
  const q = abs / factor;
  const r = abs % factor;
  const rounded = r * 2n >= factor ? q + 1n : q;
  return neg ? -rounded : rounded;
}

function formatFixed(units, places = 2) {
  const neg = units < 0n;
  const abs = neg ? -units : units;
  if (places === 0) return `${neg ? "-" : ""}${abs}`;
  const factor = 10n ** BigInt(places);
  const intPart = abs / factor;
  const fracPart = String(abs % factor).padStart(places, "0");
  return `${neg ? "-" : ""}${intPart}.${fracPart}`;
}

export function evaluateTieOut(reportedSpec, supportingSpecs, tolerance = "0", decimalPlaces = 2) {
  let tolScaled;
  let tolUnits;
  try {
    tolScaled = parseScaledDecimal(tolerance, "units");
    if (tolScaled < 0n) throw new Error("tolerance must be non-negative");
    tolUnits = quantizeHalfUp(tolScaled, decimalPlaces);
  } catch (err) {
    return { status: "not_evaluated", reason: `invalid tolerance: ${err.message}` };
  }
  let repScaled;
  try {
    repScaled = parseScaledDecimal(reportedSpec?.value, reportedSpec?.scale || "units");
  } catch (err) {
    return { status: "not_evaluated", reason: `reported value unavailable: ${err.message}`, source_ref: reportedSpec?.ref ?? null };
  }
  let sumScaled = 0n;
  for (let i = 0; i < (supportingSpecs || []).length; i++) {
    const item = supportingSpecs[i];
    const sign = item?.sign || "add";
    if (sign !== "add" && sign !== "subtract") {
      return { status: "not_evaluated", reason: `supporting[${i}] invalid sign: ${sign}` };
    }
    try {
      const val = parseScaledDecimal(item?.value, item?.scale || "units");
      sumScaled += sign === "add" ? val : -val;
    } catch (err) {
      return { status: "not_evaluated", reason: `supporting[${i}] unavailable: ${err.message}`, source_ref: item?.ref ?? null };
    }
  }
  const repU = quantizeHalfUp(repScaled, decimalPlaces);
  const expU = quantizeHalfUp(sumScaled, decimalPlaces);
  const diffU = repU - expU;
  // Compare quantized difference against unrounded tolScaled at common precision (exact parity with Python).
  const commonPlaces = Math.max(Number(DECIMAL_PREC), decimalPlaces);
  const diffCommon = (diffU < 0n ? -diffU : diffU) * (10n ** BigInt(commonPlaces - decimalPlaces));
  const tolCommon = tolScaled * (10n ** BigInt(commonPlaces - Number(DECIMAL_PREC)));
  return {
    status: diffCommon <= tolCommon ? "passed" : "failed",
    reported: formatFixed(repU, decimalPlaces),
    expected: formatFixed(expU, decimalPlaces),
    difference: formatFixed(diffU, decimalPlaces),
    tolerance: formatFixed(tolUnits, decimalPlaces),
  };
}

const DEMO_WORKSPACE = {
  workspace_id: "demo-workspace",
  workspace_name: "Riverton Synthetic Operating Report (Demo)",
  spreadsheets: {
    "spreadsheet-demo": {
      id: "spreadsheet-demo",
      name: "Synthetic Operating Report",
      sheets: {
        "sheet-demo": {
          id: "sheet-demo",
          name: "Operating Results",
          cells: [
            {
              cell: "B2",
              label: "Roads Actual",
              calculatedValue: 1200,
              linkPublished: false,
              lastPublishedAt: "2026-09-28T18:00:00Z",
              source: { dataConnectionId: "connection-demo", queryId: "query-demo" },
            },
            {
              cell: "B3",
              label: "Parks Actual",
              calculatedValue: 900,
              linkPublished: true,
              lastPublishedAt: "2026-09-29T06:00:00Z",
              source: { dataConnectionId: "connection-demo", queryId: "query-demo" },
            },
          ],
        },
      },
    },
  },
  wdata_tables: {
    "table-demo": {
      id: "table-demo",
      name: "Synthetic Department Actuals",
      datasetUpdated: "2026-09-30T06:00:00Z",
      columns: [
        { name: "department", type: "string", required: true },
        { name: "actual", type: "integer", required: true },
      ],
      datasets: [
        {
          id: "dataset-demo",
          status: "IMPORTED",
          import_errors: [{ id: "error-demo", code: 1101, lineNumber: 3, message: "Synthetic wrong type on input row." }],
        },
      ],
    },
  },
  queries: {
    "query-demo": {
      id: "query-demo",
      name: "Synthetic Department Actuals Query",
      dependencies: [{ tableId: "table-demo" }],
      updated: "2026-09-30T06:00:00Z",
      latest_job: {
        id: "query-result-demo",
        status: "COMPLETED",
        rows: [
          { department: "Roads", actual: 1250 },
          { department: "Parks", actual: 950 },
        ],
      },
    },
  },
  connections: {
    "connection-demo": {
      connectionId: "connection-demo",
      name: "Synthetic Actuals to Report",
      sourceId: "query-demo",
      destinationId: "spreadsheet-demo",
      chainId: "chain-demo",
      environmentId: "environment-demo",
      lastRun: {
        jobId: "refresh-demo-stale",
        sourceStatus: "COMPLETED",
        destinationStatus: "ERROR",
        updated: "2026-09-29T06:00:00Z",
        error: "Synthetic source schema changed.",
      },
    },
  },
  chains: {
    "chain-demo": {
      id: "chain-demo",
      environmentId: "environment-demo",
      name: "Synthetic Daily Actuals Refresh",
      disabled: false,
      hasSideEffects: false,
      runs: [
        {
          id: "run-demo-failed",
          state: "failed",
          startAt: "2026-09-30T06:00:00Z",
          endAt: "2026-09-30T06:00:05Z",
          failingNode: "Refresh Wdata Connection",
          resultText: "Synthetic source connection rejected a command.",
          logsWithheld: true,
        },
      ],
    },
  },
};

const KB_ENTRIES = [
  {
    id: "api-202-async-operations",
    category: "platform-api",
    tags: ["202", "async", "operation", "location", "poll", "write", "readback"],
    title: "202 Accepted is not completion — poll operations and verify by readback",
    summary: "Workiva Platform write endpoints return HTTP 202 with a Location header pointing to /operations/{id}. Never treat 202 as applied: poll until terminal status (completed/failed/cancelled), never auto-retry a write once sent without checking state, and re-read destination cells/tables.",
    recovery: "Poll GET /operations/{operationId} with bounded backoff, then perform destination readback.",
    official_url: "https://developers.workiva.com/platform-v1/platform-getoperationbyid/",
  },
  {
    id: "api-pagination-next-link",
    category: "platform-api",
    tags: ["pagination", "nextlink", "cursor", "truncation", "partial", "list"],
    title: "Silent pagination truncation — follow @nextLink / cursor until exhausted",
    summary: "Platform list endpoints return @nextLink and Wdata/Chains endpoints return cursor tokens. Stopping at page 1 silently drops sheets, sections, datasets, or chain runs and causes false READY verdicts. Always exhaust pages or explicitly flag `truncated: true` and return HOLD/INCOMPLETE.",
    recovery: "Follow @nextLink or cursor to null; if a safety page cap hits, mark checks_complete=false and refuse READY.",
    official_url: "https://developers.workiva.com/platform-v1/platform-overview/",
  },
  {
    id: "api-429-rate-limits",
    category: "platform-api",
    tags: ["429", "rate-limit", "retry-after", "throttle", "backoff", "concurrency"],
    title: "HTTP 429 rate limits — honor Retry-After across concurrent workers",
    summary: "Workiva enforces per-workspace and per-identity rate limits. Uncoordinated retries amplify 429 storms. Honor the Retry-After header, cap concurrent reads (default <= 4), and never retry non-idempotent POST writes blindly.",
    recovery: "Sleep Retry-After seconds with jitter, reduce concurrency, and retry read-only GETs only.",
    official_url: "https://developers.workiva.com/platform-v1/platform-overview/",
  },
  {
    id: "wdata-refresh-destination-status",
    category: "wdata",
    tags: ["wdata", "connection", "refresh", "status", "stale", "destinationStatus", "sourceStatus"],
    title: "Connection refresh masking — check both sourceStatus and destinationStatus",
    summary: "GET /s/wdata/prep/api/v1/connections/{id}/status returns separate sourceStatus and destinationStatus fields. A refresh where sourceStatus=COMPLETED and destinationStatus=RUNNING or ERROR is NOT complete—using lastRun or sourceStatus alone produces false READY verdicts on stale spreadsheets.",
    recovery: "Inspect both sourceStatus and destinationStatus for the exact jobId; treat any non-COMPLETED state as HOLD.",
    official_url: "https://developers.workiva.com/wdata-v1/wdata-getconnectionstatus/",
  },
  {
    id: "wdata-import-errors-and-csv-types",
    category: "wdata",
    tags: ["wdata", "csv", "dataset", "import", "error", "schema", "key", "leading-zero"],
    title: "Wdata dataset import errors — screen CSV schema, types, and exact-text keys locally first",
    summary: "Wdata rejects or silently corrupts loads on duplicate headers, ragged row widths, unquoted decimals, non-ISO dates, or numeric-looking IDs whose leading zeros are coerced by float parsers. Always run exact-text CSV screening and check GET /s/wdata/prep/api/v1/file/{datasetId}/error.",
    recovery: "Run validate_data_load locally before upload; inspect dataset import errors on any partial load.",
    official_url: "https://developers.workiva.com/wdata-v1/wdata-listfileerrors/",
  },
  {
    id: "linked-table-empty-rest-read",
    category: "documents",
    tags: ["document", "table", "linked", "empty", "rest", "export", "pdf", "publish"],
    title: "Linked document tables can read empty/partial via REST — export decides visual truth",
    summary: "A partial or empty REST cell read on a linked document table does not prove content was deleted, and unpublished source edits do not propagate to destination links until links are published. Verify visual and final-report state via document/section export and link publication timestamps.",
    recovery: "Check link publication status and verify final rendered content via PDF/DOCX export.",
    official_url: "https://developers.workiva.com/platform-v1/platform-exportdocument/",
  },
  {
    id: "spreadsheet-import-limits",
    category: "spreadsheets",
    tags: ["xlsx", "import", "limits", "16mb", "3000000", "cells", "sheets", "rows", "columns", "characters"],
    title: "Workiva Spreadsheet import limits — preflight XLSX before uploading",
    summary: "Official Workiva spreadsheet ceilings: 16 MB file size, 1,000 sheets, 3,000,000 cells, 1,048,576 rows, 16,384 columns, 100 characters per sheet name, and 32,767 characters per cell. Stale XML <dimension> tags can hide true cell counts; stream actual cell records before upload.",
    recovery: "Run preflight_workbook_import on the local XLSX before initiating a Workiva import.",
    official_url: "https://support.workiva.com/hc/en-us/articles/9304473934612-Spreadsheet-feature-limits",
  },
  {
    id: "numbers-stay-numbers-formatting",
    category: "spreadsheets",
    tags: ["format", "number", "decimal", "rounding", "text", "formula", "tie-out"],
    title: "Numbers stay numbers — never write display strings, TEXT(), or pre-rounded values",
    summary: "Writing formatted display strings, TEXT() wrappers, or pre-rounded numbers breaks downstream links, rollforwards, and tie-outs. Keep full precision in numeric values, sum before rounding (HALF_UP), and apply presentation via Workiva value formats.",
    recovery: "Use check_report_readiness with explicit scales (units/thousands/millions) and exact Decimal arithmetic.",
    official_url: "https://developers.workiva.com/platform-v1/platform-applyformats/",
  },
  {
    id: "chains-history-envelope-and-rerun-gate",
    category: "chains",
    tags: ["chains", "run", "failed", "history", "chainExecutors", "rerun", "environment"],
    title: "Chains run inspection — parse data.chainExecutors and gate reruns on side effects",
    summary: "Chains execution history returns a data.chainExecutors envelope with explicit cursor pagination. A failed run's summary metadata may not identify the first failing command when raw logs are withheld. Never rerun a Chain with side effects (exports, emails, ERP writes) without explicit operator confirmation.",
    recovery: "Use diagnose_chain_failure to verify chain/environment binding, inspect latest failure, and evaluate safe-rerun eligibility.",
    official_url: "https://developers.workiva.com/chains-v1/chains-getchainrunhistory/",
  },
  {
    id: "official-workiva-mcp-pairing",
    category: "architecture",
    tags: ["mcp", "official", "oauth", "chatgpt", "claude", "pairing"],
    title: "Pairing Lockfield with Workiva's official MCP and API Docs MCP",
    summary: "Use Workiva's official Workiva MCP (user-permissioned OAuth) for live workspace access, Workiva's official API Documentation MCP for raw endpoint specs, and Lockfield's read-only checks for stale-value tracing, exact-decimal tie-outs, CSV/XLSX preflight, and READY/HOLD/INCOMPLETE verdicts.",
    recovery: "Keep public assistant connections read-only and credential-free via Lockfield's MCP server; use Workiva's official MCP or exported snapshots for live workspaces.",
    official_url: "https://developers.workiva.com/",
  },
  {
    id: "response-size-cap-and-csv-queries",
    category: "wdata",
    tags: ["query", "csv", "2mb", "response_too_large", "limit", "download"],
    title: "2 MB response cap on Wdata query CSV downloads — bound queries server-side",
    summary: "Requesting a client-side row slice does not shrink the upstream Wdata CSV download. Stop reading past 2 MB and return response_too_large explicitly rather than truncating silently.",
    recovery: "Filter or aggregate in the Wdata query definition (WHERE / GROUP BY / fiscal period parameters) before downloading.",
    official_url: "https://developers.workiva.com/wdata-v1/wdata-downloadqueryresult/",
  },
  {
    id: "tied-totals-still-held",
    category: "reporting",
    tags: ["hold", "ready", "tie-out", "stale", "unmapped", "residual", "unpublished", "blank", "dash"],
    title: "Why a report is HOLD even when face totals tie",
    summary: "Matching totals do NOT prove report readiness. A report must remain HOLD when any supporting source is stale, a connection refresh destination failed/is still running, a link edit is unpublished, a dataset has unresolved import errors, an account/department is unmapped with non-zero residual, or a supporting cell is blank, a dash, or an uncalculated formula.",
    recovery: "Run check_report_readiness to inspect math, lineage freshness, link publication, and mapping residuals together.",
    official_url: "https://support.workiva.com/hc/en-us/sections/360006745611-Linking",
  },
  {
    id: "rollforward-copy-archive-and-dialog-defaults",
    category: "reporting",
    tags: ["rollforward", "copy", "archive", "edit", "connections", "defaults", "input-cells"],
    title: "Rollforward Copy-to-Archive vs Copy-to-Edit and unchecked dialog defaults",
    summary: "Use Copy to Archive rather than Copy to Edit for Wdata-bound workbooks unless an authoritative runbook proves connection direction. In Workiva copy/roll-forward dialogs, Collected values, Supporting notes, Input cell values, Comments, and Attachments default UNCHECKED while Tasks and Connections default CHECKED—unconfirmed defaults silently drop manual adjustments or break prior snapshots.",
    recovery: "Confirm Archive vs Edit procedure version and inspect every rollforward copy checkbox before running a period rollover.",
    official_url: "https://support.workiva.com/hc/en-us/sections/360006745611-Linking",
  },
  {
    id: "publishability-vs-math-tieout",
    category: "reporting",
    tags: ["publish", "pdf", "render", "highlight", "toc", "tie-out", "independent-review"],
    title: "Schedule tie-outs do not prove PDF publishability or independent review sign-off",
    summary: "A report whose internal schedule math ties cleanly can still fail final publication due to PDF export errors, yellow highlight bleed, clickable print table-of-contents styling, comparative prior-period drift, static companion workbooks with zero formulas, or sole-builder self-review.",
    recovery: "Separate calculation tie-out from PDF render inspection, owner confirmation gates, and independent non-builder review.",
    official_url: "https://developers.workiva.com/platform-v1/platform-exportdocument/",
  },
  {
    id: "detail-vs-control-and-sign-unit-contracts",
    category: "wdata",
    tags: ["wdata", "sign", "units", "thousands", "wildcard", "control-total", "equilibrium", "rollforward", "blank"],
    title: "Separate non-additive control totals, check {+1,-1} signs, units, and wildcards",
    summary: "Mixing subtotal/control or history-only rows into additive detail sums double-counts totals; grand total zero can mask per-entity imbalances; and literal '(blank)' strings, Excel wildcards (* ? ~), unvalidated sign multipliers outside {+1,-1}, or unscaled vs thousands mismatches corrupt rollups without raising CSV syntax errors.",
    recovery: "Pass intake_contract to validate_data_load to isolate control rows, verify per-group equilibrium and beg+net=end, and reject wildcards.",
    official_url: "https://developers.workiva.com/wdata-v1/wdata-overview/",
  },
  {
    id: "workspace-credential-and-connector-enablement",
    category: "chains",
    tags: ["workspace", "oauth", "credential", "connector", "sftp", "upload", "folder", "chain"],
    title: "Workspace OAuth boundaries, licensed-vs-enabled connectors, and upload folder ambiguity",
    summary: "Purchasing premium connectors in a Workiva account does not enable them inside a workspace until an admin enables them; similarly, default org credentials must never execute against the wrong target workspace, and duplicate upload folders create silent drift.",
    recovery: "Verify workspace-scoped OAuth boundary, connector enabled state, and pinned upload folder via diagnose_chain_failure before running Chains.",
    official_url: "https://developers.workiva.com/chains-v1/chains-overview/",
  },
  {
    id: "operator-handoff-and-restore-proof",
    category: "architecture",
    tags: ["handoff", "operator", "restore", "rollback", "replay", "route", "service-account"],
    title: "Operator handoff requires route exercise, recipient replay, and restore readback proof",
    summary: "Service-account runs, proposed architecture options, view-only recordings, or platform maintenance announcements do not prove that an organization's named preparer/operator can run a cycle, replay uploads/exports, or restore from an exact pre-change snapshot.",
    recovery: "Require named operator route exercise, destination upload + recipient replay, and pre-change snapshot + restore + downstream readback.",
    official_url: "https://developers.workiva.com/",
  },
];

function isValidDate(val) {
  const m = DATE_RE.exec(val);
  if (!m) return false;
  const y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
  const dt = new Date(Date.UTC(y, mo - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d;
}

function checkCsvValue(val, kind) {
  if (kind === "string") return true;
  if (kind === "integer") return CSV_INTEGER_RE.test(val) && val.length <= 1024;
  if (kind === "decimal") return parseCsvScaledDecimal(val) !== null;
  if (kind === "boolean") return val === "true" || val === "false";
  if (kind === "date") return isValidDate(val);
  if (kind === "timestamp") return TIMESTAMP_RE.test(val) && !Number.isNaN(Date.parse(val));
  return null;
}

function canonVal(v) {
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const ordered = {};
    for (const k of Object.keys(v).sort()) ordered[k] = canonVal(v[k]);
    return JSON.stringify(ordered);
  }
  return v;
}

function parseCsvRows(csvText) {
  const rows = [];
  let row = [];
  let field = "";
  let inQuotes = false;
  const text = csvText.replace(/^\uFEFF/, "");
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      if (field.length > 0) throw new Error("Unexpected quote in unquoted CSV field.");
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }
  if (inQuotes) throw new Error("Unterminated quoted field in CSV.");
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows;
}

function evaluateTraceContract(ec, cellObj, query, rootCauses, unverified) {
  const out = {};
  const expP = ec.expected_period !== undefined && ec.expected_period !== null ? ec.expected_period : ec.intended_year;
  const obsP = ec.observed_period !== undefined && ec.observed_period !== null
    ? ec.observed_period
    : (ec.observed_year ?? query?.period ?? cellObj?.period);

  if (ec.period_required && (expP === null || expP === undefined || expP === "")) {
    out.period_check = "not_assessed";
    unverified.push("period_contract_absent");
  } else if (expP !== null && expP !== undefined && expP !== "") {
    if (obsP === null || obsP === undefined || obsP === "") {
      out.period_check = "not_assessed";
      unverified.push("observed_period_missing");
    } else if (String(obsP) !== String(expP)) {
      out.period_check = "HOLD";
      rootCauses.push({
        code: "period_mismatch",
        observed_period: obsP,
        expected_period: expP,
        detail: `Observed period ${obsP} does not match expected period ${expP}.`,
      });
    } else {
      out.period_check = "PASS";
    }
  }

  if (ec.expected_binding !== undefined && ec.expected_binding !== null) {
    const expB = ec.expected_binding;
    const obsB = ec.observed_binding || {};
    const missingB = Object.keys(expB).filter((k) => expB[k] !== null && expB[k] !== undefined && (obsB[k] === undefined || obsB[k] === null || obsB[k] === ""));
    const mismatches = Object.keys(expB)
      .filter((k) => !missingB.includes(k) && canonVal(obsB[k]) !== canonVal(expB[k]))
      .map((k) => ({ field: k, expected: expB[k], observed: obsB[k] }));
    if (mismatches.length) {
      const first = mismatches[0];
      const code = first.field === "consumer_object" ? "consumer_object_mismatch" : "consumer_binding_mismatch";
      rootCauses.push({
        code,
        field: first.field,
        expected: first.expected,
        observed: first.observed,
        mismatches,
        amount_equality_resolves_identity: false,
        detail: `Consumer binding mismatch on ${first.field}.`,
      });
      out.binding_status = "HOLD";
    } else if (missingB.length) {
      unverified.push("incomplete_consumer_binding");
      out.binding_status = "INCOMPLETE";
      out.missing_binding_fields = missingB;
    } else {
      out.binding_status = "PASS";
    }
  }

  if (ec.key_cardinality !== undefined && ec.key_cardinality !== null) {
    const kc = ec.key_cardinality;
    const reqFields = kc.required_key_fields || [];
    const supKey = kc.supplied_key || {};
    const missingKf = reqFields.filter((f) => supKey[f] === undefined || supKey[f] === null || supKey[f] === "");
    if (missingKf.length) {
      unverified.push("missing_key_fields");
      out.cardinality = {
        mapping_status: "INCOMPLETE",
        reason: "missing_key_component",
        missing_key_fields: missingKf,
        arbitrary_row_selection: false,
      };
    } else {
      const mCount = kc.matches === undefined || kc.matches === null
        ? Number(kc.matches_observed || 0)
        : kc.matches.length;
      const completeSearch = Boolean(kc.complete_search ?? true);
      const mappingReq = Boolean(kc.mapping_required ?? true);
      if (mCount > 1) {
        const code = completeSearch ? "ambiguous_complete_key" : "known_ambiguous_key";
        rootCauses.push({
          code,
          match_count: mCount,
          aggregate_or_first_match_selected: false,
          evidence_complete: completeSearch,
          detail: `Key matched ${mCount} records; refusing arbitrary or equal-amount selection.`,
        });
        if (!completeSearch) unverified.push("partial_search_result");
        out.cardinality = { mapping_status: "HOLD", reason: code, evidence_complete: completeSearch };
      } else if (mCount === 0 && mappingReq) {
        if (completeSearch) {
          rootCauses.push({
            code: "required_mapping_not_found",
            inferred_mapping: false,
            accounting_error_proven: false,
            detail: "Required complete key matched 0 records in complete search.",
          });
          out.cardinality = { mapping_status: "HOLD", reason: "required_mapping_not_found" };
        } else {
          unverified.push("partial_search_no_match");
          out.cardinality = { mapping_status: "INCOMPLETE", uniqueness_verified: false };
        }
      } else if (mCount === 1 && !completeSearch) {
        unverified.push("partial_search_uniqueness_unverified");
        out.cardinality = { mapping_status: "INCOMPLETE", uniqueness_verified: false };
      } else {
        out.cardinality = {
          mapping_status: "PASS",
          scope: "supplied_key_identity_only",
          overall_report_ready: false,
          owner_approval_verified: false,
        };
      }
    }
    if (kc.source_unmatched_count !== undefined && kc.source_unmatched_count !== null &&
        kc.displayed_unmatched_count !== undefined && kc.displayed_unmatched_count !== null &&
        Number(kc.source_unmatched_count) > Number(kc.displayed_unmatched_count)) {
      const missingRows = Number(kc.source_unmatched_count) - Number(kc.displayed_unmatched_count);
      rootCauses.push({
        code: "unmatched_worklist_truncated",
        source_unmatched_count: Number(kc.source_unmatched_count),
        displayed_unmatched_count: Number(kc.displayed_unmatched_count),
        missing_worklist_rows: missingRows,
        all_rows_disposed: false,
        detail: `Unmatched worklist truncated: ${kc.displayed_unmatched_count} shown of ${kc.source_unmatched_count}.`,
      });
      unverified.push("truncated_unmatched_worklist");
    }
  }
  return out;
}

export function traceStaleValue(args = {}) {
  const spreadsheet_id = args.spreadsheet_id || "spreadsheet-demo";
  const sheet_id = args.sheet_id || "sheet-demo";
  const cell = args.cell || "B2";
  const ws = args.workspace_snapshot || DEMO_WORKSPACE;
  const mode = args.workspace_snapshot ? "caller_snapshot" : "demo";
  const sheet = ws?.spreadsheets?.[spreadsheet_id]?.sheets?.[sheet_id];
  if (!sheet) {
    return {
      tool: "trace_stale_value",
      mode,
      verdict: "INCOMPLETE",
      root_cause_verified: false,
      missing_dependencies: [],
      reason: `Sheet ${sheet_id} not found.`,
      unverified: ["cell_lineage", "connection_status", "query_status", "dataset_errors", "chain_runs"],
    };
  }
  const cellObj = (sheet.cells || []).find((c) => c.cell === cell);
  if (!cellObj) {
    return {
      tool: "trace_stale_value",
      mode,
      verdict: "INCOMPLETE",
      root_cause_verified: false,
      missing_dependencies: [],
      reason: `Cell ${cell} not found.`,
      unverified: ["cell_lineage"],
    };
  }
  const connId = cellObj.source?.dataConnectionId;
  const queryId = cellObj.source?.queryId;
  const conn = connId ? ws.connections?.[connId] : null;
  const query = queryId ? ws.queries?.[queryId] : null;
  const datasetErrors = [];
  const missingDependencies = [];
  for (const dep of query?.dependencies || []) {
    const tid = dep.tableId;
    const tbl = ws.wdata_tables?.[tid];
    if (tbl) {
      for (const ds of tbl.datasets || []) {
        for (const err of ds.import_errors || []) datasetErrors.push({ dataset_id: ds.id, ...err });
      }
    } else if (tid) {
      missingDependencies.push(tid);
    }
  }
  const chain = conn?.chainId ? ws.chains?.[conn.chainId] : null;
  const latestRun = chain?.runs?.[0] || null;
  const root_causes = [];
  const unverified = [];
  for (const tid of missingDependencies) unverified.push(`missing_table_dependency:${tid}`);

  if (ws.pagination_truncated) {
    root_causes.push({ code: "pagination_truncated", detail: "Upstream pagination truncated." });
    unverified.push("truncated_upstream_pages");
  }
  if (cellObj.linkPublished === false) {
    root_causes.push({ code: "unpublished_link", detail: `Cell ${sheet.name || sheet_id}!${cell} has unpublished link edits.` });
  }
  if (conn?.lastRun) {
    if (conn.lastRun.destinationStatus !== "COMPLETED" || conn.lastRun.sourceStatus !== "COMPLETED") {
      root_causes.push({
        code: "connection_refresh_not_complete",
        connection_id: connId,
        source_status: conn.lastRun.sourceStatus,
        destination_status: conn.lastRun.destinationStatus,
        error: conn.lastRun.error,
      });
    }
  } else {
    unverified.push("connection_status");
  }
  if (query?.latest_job) {
    if (query.latest_job.status !== "COMPLETED") {
      root_causes.push({ code: "query_not_completed", query_id: queryId, status: query.latest_job.status });
    }
    const label = String(cellObj.label || "").split(" ")[0].toLowerCase();
    const labelMatches = (query.latest_job.rows || []).filter((r) => label && String(r.department || "").toLowerCase() === label);
    if (labelMatches.length > 1) {
      root_causes.push({ code: "ambiguous_label_match", label, match_count: labelMatches.length });
    } else if (labelMatches.length === 1) {
      const match = labelMatches[0];
      if (match.actual !== undefined && match.actual !== null && cellObj.calculatedValue !== undefined && cellObj.calculatedValue !== null &&
          String(match.actual) !== String(cellObj.calculatedValue)) {
        root_causes.push({ code: "query_report_value_drift", report_value: cellObj.calculatedValue, latest_query_value: match.actual });
      }
    }
  } else {
    unverified.push("query_result");
  }
  if (datasetErrors.length) root_causes.push({ code: "dataset_import_errors", count: datasetErrors.length, sample: datasetErrors.slice(0, 5) });
  if (chain) {
    if (!latestRun) {
      unverified.push("chain_runs");
    } else if (latestRun.state === "failed") {
      root_causes.push({ code: "upstream_chain_failed", chain_id: chain.id, run_id: latestRun.id, failing_node: latestRun.failingNode });
      unverified.push("raw_chain_command_logs");
    }
  } else if (conn?.chainId) {
    unverified.push("chain_runs");
  }

  let contractChecks = null;
  if (args.expected_contract !== undefined && args.expected_contract !== null) {
    contractChecks = evaluateTraceContract(args.expected_contract, cellObj, query, root_causes, unverified);
  }
  const verdict = root_causes.length ? "HOLD" : unverified.length ? "INCOMPLETE" : "READY";
  const res = {
    tool: "trace_stale_value",
    mode,
    verdict,
    root_cause_verified: verdict === "READY" && unverified.length === 0,
    missing_dependencies: missingDependencies,
    target: { spreadsheet_id, sheet_id, cell, observed_value: cellObj.calculatedValue, link_published: cellObj.linkPublished },
    root_causes,
    unverified,
  };
  if (contractChecks !== null) res.contract_checks = contractChecks;
  return res;
}

function normTypeName(t) {
  const k = String(t || "").trim().toLowerCase();
  return TYPE_ALIASES[k] || k;
}

export function validateDataLoad(args = {}) {
  const isDemo = args.csv_text === undefined && args.columns === undefined && args.workspace_snapshot === undefined && args.intake_contract === undefined;
  const csv_text = isDemo ? "department,actual\nRoads,1250\nParks,950\n" : args.csv_text;
  const table_id = args.table_id ?? (isDemo ? "table-demo" : null);
  const ws = args.workspace_snapshot ?? ((table_id || isDemo) ? DEMO_WORKSPACE : null);

  let rawColumns = isDemo ? DEMO_WORKSPACE.wdata_tables["table-demo"].columns : args.columns;
  if (!rawColumns && ws && table_id && ws.wdata_tables?.[table_id]) {
    rawColumns = ws.wdata_tables[table_id].columns;
  }
  const mode = isDemo ? "demo" : "caller_csv";
  if (!rawColumns || !Array.isArray(rawColumns) || rawColumns.length === 0) {
    return { tool: "validate_data_load", mode, verdict: "INCOMPLETE", error: "No schema columns supplied and table_id not found in workspace snapshot." };
  }
  if (typeof csv_text !== "string" || !csv_text || csv_text.includes("\x00")) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: "Supply non-empty CSV text without NUL bytes." };
  }
  const csvBytes = new TextEncoder().encode(csv_text).byteLength;
  if (csvBytes > MAX_CSV_BYTES) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: `CSV exceeds ${MAX_CSV_BYTES} UTF-8 bytes; no partial pass is returned.` };
  }
  const maxIssues = Number.isInteger(args.max_issues) ? args.max_issues : 50;
  if (maxIssues < 1 || maxIssues > 100) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: "max_issues must be an integer between 1 and 100." };
  }

  const columns = [];
  const seenColNames = new Set();
  for (const c of rawColumns) {
    if (!c || typeof c !== "object" || typeof c.name !== "string" || !c.name.trim() || c.name.length > 128) {
      return { tool: "validate_data_load", mode, verdict: "HOLD", error: "Invalid schema column definition." };
    }
    if (seenColNames.has(c.name)) {
      return { tool: "validate_data_load", mode, verdict: "HOLD", error: `Duplicate schema column name: ${c.name}` };
    }
    seenColNames.add(c.name);
    columns.push({ name: c.name, type: normTypeName(c.type), required: Boolean(c.required) });
  }
  const colNames = columns.map((c) => c.name);
  const schemaTypes = Object.fromEntries(columns.map((c) => [c.name, c.type]));
  const mapping = args.mapping !== undefined ? args.mapping : (isDemo ? { Roads: "Public Works", Parks: "Community Services" } : null);
  const mapping_column = args.mapping_column ?? (isDemo ? "department" : null);
  const amount_column = args.amount_column ?? (isDemo ? "actual" : null);
  const key_columns = args.key_columns || [];
  if (key_columns.length > 8 || new Set(key_columns).size !== key_columns.length || key_columns.some((k) => !colNames.includes(k))) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: "key_columns must be at most 8 distinct schema column names." };
  }

  let rows;
  try {
    rows = parseCsvRows(csv_text);
  } catch (err) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: err.message };
  }
  if (!rows.length || rows[0].length < 1 || rows[0].length > MAX_CSV_COLUMNS) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: "CSV header is missing or exceeds limits." };
  }

  const ic = args.intake_contract || {};
  const hasIc = args.intake_contract !== undefined && args.intake_contract !== null;

  const header = rows[0];
  const positions = new Map();
  header.forEach((h, idx) => {
    if (!positions.has(h)) positions.set(h, []);
    positions.get(h).push(idx);
  });

  const issues = [];
  let issueCount = 0;
  let errorCount = 0;
  let unknownCount = 0;
  const addIssue = (item, severity = "error") => {
    issueCount++;
    if (severity === "error") errorCount++;
    if (severity === "unknown") unknownCount++;
    if (issues.length < maxIssues) issues.push({ severity, ...item });
  };

  for (const [h, idxs] of positions.entries()) {
    if (idxs.length > 1) addIssue({ code: "duplicate_header", row: 1, column: h, occurrences: idxs.length });
    if (!colNames.includes(h)) addIssue({ code: "unexpected_column", row: 1, column: h });
  }
  for (const name of colNames) {
    if (!positions.has(name)) addIssue({ code: "missing_column", row: 1, column: name });
  }
  const orderMatches = header.length === colNames.length && header.every((h, idx) => h === colNames[idx]);
  if (!orderMatches && header.length === colNames.length && new Set(header).size === new Set(colNames).size && header.every((h) => colNames.includes(h))) {
    addIssue({ code: "column_order_mismatch", row: 1 });
  }
  for (const col of columns) {
    if (!SUPPORTED_TYPES.has(col.type)) addIssue({ code: "unsupported_column_type", column: col.name, declared_type: col.type }, "unknown");
  }
  const mc = ic.mapping_contract || {};
  const mappingKeyCols = mc.mapping_key_columns?.length ? [...mc.mapping_key_columns] : (mapping_column ? [mapping_column] : []);
  if (mapping !== null) {
    if (!mappingKeyCols.length) {
      addIssue({ code: "missing_mapping_column", row: 1, detail: "mapping supplied without mapping_column" });
    } else if (mapping_column && (!positions.has(mapping_column) || positions.get(mapping_column).length !== 1)) {
      addIssue({ code: "missing_mapping_column", row: 1, column: mapping_column });
    }
    if (amount_column && (!positions.has(amount_column) || positions.get(amount_column).length !== 1)) {
      addIssue({ code: "missing_amount_column", row: 1, column: amount_column });
    }
  }

  const contractMeta = {};
  if (hasIc) {
    if (ic.period_required && (ic.intended_period === null || ic.intended_period === undefined || ic.intended_period === "") && !ic.allowed_periods?.length) {
      addIssue({ code: "period_contract_absent", row: 1, period_check: "not_assessed" }, "unknown");
      contractMeta.period_check = "not_assessed";
    }
    for (const [colName, rawInType] of Object.entries(ic.incoming_types || {})) {
      if (colName in schemaTypes) {
        const observedT = normTypeName(rawInType);
        if (observedT !== schemaTypes[colName]) {
          addIssue({ code: "import_type_mismatch", row: 1, column: colName, expected_type: schemaTypes[colName], incoming_type: observedT, silent_key_coercion: false });
        }
      }
    }
    for (const [colName, rule] of Object.entries(ic.date_serial_coercion_checks || {})) {
      const expPat = rule?.expected_pattern ? new RegExp(`^(?:${rule.expected_pattern})$`) : null;
      for (const rawVal of rule?.observed_values || []) {
        const s = String(rawVal);
        if (CSV_INTEGER_RE.test(s) && Number(s) >= 20000 && Number(s) <= 80000 && (!expPat || !expPat.test(s))) {
          addIssue({ code: "date_serial_key_coercion", row: 1, column: colName, observed: s, silent_key_coercion: false });
        }
      }
    }
    if (ic.units_required && (!ic.expected_units || !ic.observed_units)) {
      addIssue({ code: "units_not_specified" }, "unknown");
    } else if (ic.expected_units && ic.observed_units && String(ic.expected_units).toLowerCase() !== String(ic.observed_units).toLowerCase()) {
      addIssue({ code: "unit_scale_mismatch", expected_units: ic.expected_units, observed_units: ic.observed_units });
    }
    if (ic.sign_required && (!ic.expected_sign_convention || !ic.observed_sign_convention)) {
      addIssue({ code: "sign_convention_not_specified" }, "unknown");
    } else if (ic.expected_sign_convention && ic.observed_sign_convention && String(ic.expected_sign_convention).toLowerCase() !== String(ic.observed_sign_convention).toLowerCase()) {
      addIssue({ code: "sign_convention_mismatch", expected_sign_convention: ic.expected_sign_convention, observed_sign_convention: ic.observed_sign_convention });
    }
    if (ic.load_mode === "append") {
      const overlapReq = ic.overlap_check_required ?? true;
      if (ic.existing_scope_complete === false && overlapReq) {
        addIssue({ code: "append_existing_scope_incomplete", overlap_check: "not_assessed", disjointness_verified: false }, "unknown");
        contractMeta.overlap_check = "not_assessed";
        contractMeta.disjointness_verified = false;
      }
    } else if (ic.load_mode === "replace") {
      if (!ic.intended_dataset || !ic.expected_revision || !ic.observed_dataset || !ic.observed_revision) {
        addIssue({ code: "replacement_target_unverified", writes_authorized: false }, "unknown");
        contractMeta.writes_authorized = false;
      } else if (ic.intended_dataset !== ic.observed_dataset || ic.expected_revision !== ic.observed_revision) {
        addIssue({
          code: "replacement_target_mismatch",
          row: 1,
          intended_dataset: ic.intended_dataset,
          observed_dataset: ic.observed_dataset,
          expected_revision: ic.expected_revision,
          observed_revision: ic.observed_revision,
          writes_authorized: false,
        });
        contractMeta.writes_authorized = false;
      }
    }
    if (mc.source_unmatched_count !== undefined && mc.source_unmatched_count !== null &&
        mc.displayed_unmatched_count !== undefined && mc.displayed_unmatched_count !== null &&
        Number(mc.source_unmatched_count) > Number(mc.displayed_unmatched_count)) {
      addIssue({
        code: "unmatched_worklist_truncated",
        source_unmatched_count: Number(mc.source_unmatched_count),
        displayed_unmatched_count: Number(mc.displayed_unmatched_count),
        missing_worklist_rows: Number(mc.source_unmatched_count) - Number(mc.displayed_unmatched_count),
        all_rows_disposed: false,
      });
      contractMeta.coverage_status = "INCOMPLETE";
    }
    if (mc.complete_search === false) {
      if (Number(mc.matches_observed || 0) > 1) addIssue({ code: "known_ambiguous_key", matches_observed: Number(mc.matches_observed), evidence_complete: false });
      else if (mc.matches_observed === 1) addIssue({ code: "partial_search_uniqueness_unverified", uniqueness_verified: false }, "unknown");
    }
    for (const [mk, mrows] of Object.entries(mc.lookup_matches || {})) {
      if ((mrows || []).length > 1) addIssue({ code: "ambiguous_complete_key", key: mk, match_count: mrows.length, aggregate_or_first_match_selected: false });
    }
    for (const mkcol of mc.mapping_key_columns || []) {
      if (!positions.has(mkcol) || positions.get(mkcol).length !== 1) addIssue({ code: "missing_mapping_column", row: 1, column: mkcol });
    }
  }

  const periodCol = ic.period_column;
  const allowedPeriods = new Set();
  if (ic.intended_period !== undefined && ic.intended_period !== null && ic.intended_period !== "") allowedPeriods.add(String(ic.intended_period));
  for (const ap of ic.allowed_periods || []) allowedPeriods.add(String(ap));
  const entityCol = ic.entity_column;
  const allowedEntities = new Set((ic.allowed_entities || []).map(String));
  const existingKeysSet = new Set((ic.existing_keys || []).map((ek) => ek.map(String).join("\u001f")));
  const signMultCol = ic.sign_multiplier_column;
  const wildcardCheck = Boolean(ic.wildcard_key_check);
  const rejectBlankSentinel = ic.reject_blank_sentinel ?? hasIc;
  const blankSemantics = ic.blank_semantics;
  const approvalCol = ic.approval_column;

  const roleCol = ic.row_role_column;
  const additiveRoles = new Set(ic.additive_roles || ["DETAIL", "CURRENT"]);
  const controlRoles = new Set(ic.control_total_roles || ["CONTROL_TOTAL", "SUBTOTAL"]);
  const nonInputRoles = new Set(ic.non_input_roles || ["history_only_total", "derived", "HISTORY"]);
  const consumptionCol = ic.consumption_flag_column;
  const writeFlagCol = ic.write_requested_column;
  const eqCols = ic.equilibrium_group_columns || [];
  const rfCols = ic.rollforward_columns || null;

  const totals = {};
  for (const col of columns) {
    if (col.type === "integer" || col.type === "decimal") {
      totals[col.name] = { total: 0n, validated_nonempty_values: 0, invalid_values: 0 };
    }
  }
  const seenKeys = new Map();
  const mappedGroups = {};
  const unmappedKeys = {};
  let unmappedAmt = 0n;
  let duplicateKeyCount = 0;
  let missingKeyCount = 0;
  let invalidWidthRows = 0;
  let detailTotal = 0n;
  let controlTotal = 0n;
  let controlRowsSeen = 0;
  const eqSums = new Map();
  const structuralErrors = errorCount;

  const rowCount = Math.max(0, rows.length - 1);
  if (rowCount > MAX_CSV_ROWS) {
    return { tool: "validate_data_load", mode, verdict: "HOLD", error: `CSV exceeds ${MAX_CSV_ROWS} data rows; no partial pass is returned.` };
  }

  for (let i = 1; i < rows.length; i++) {
    const r = rows[i];
    const rowNo = i + 1;
    if (r.some((v) => v.length > MAX_CSV_FIELD_CHARS)) {
      return { tool: "validate_data_load", mode, verdict: "HOLD", error: `CSV field exceeds ${MAX_CSV_FIELD_CHARS} characters.` };
    }
    if (r.length !== header.length) {
      invalidWidthRows++;
      addIssue({ code: "row_width_mismatch", row: rowNo, expected_columns: header.length, actual_columns: r.length });
      continue;
    }
    const rec = {};
    for (const [h, idxs] of positions.entries()) if (idxs.length === 1) rec[h] = r[idxs[0]];
    const rowRole = roleCol ? rec[roleCol] : null;
    const isControl = Boolean(roleCol && controlRoles.has(rowRole));
    const isNonInput = Boolean((roleCol && nonInputRoles.has(rowRole)) || (consumptionCol && ["false", "no", "0"].includes(String(rec[consumptionCol] || "").trim().toLowerCase())));
    const isAdditive = !isControl && !isNonInput && (!roleCol || !additiveRoles.size || additiveRoles.has(rowRole));

    for (const col of columns) {
      if (!(col.name in rec)) continue;
      const val = rec[col.name];
      if (val === "") {
        if (blankSemantics === "unapproved" && col.name === amount_column) {
          addIssue({ code: "unapproved_blank_amount", row: rowNo, column: col.name, implicit_zero: false }, "unknown");
          continue;
        }
        if (col.required) {
          addIssue({ code: "required_value_missing", row: rowNo, column: col.name });
          if (col.name in totals) totals[col.name].invalid_values++;
        }
        continue;
      }
      const ok = checkCsvValue(val, col.type);
      if (ok === false) {
        addIssue({ code: "invalid_value_type", row: rowNo, column: col.name, expected_type: col.type });
        if (col.name in totals) totals[col.name].invalid_values++;
      } else if (ok && col.name in totals) {
        const parsed = parseCsvScaledDecimal(val);
        if (parsed !== null && (!roleCol || isAdditive)) totals[col.name].total += parsed;
        totals[col.name].validated_nonempty_values++;
      }
    }

    const sentinelCols = [...new Set([...key_columns, ...mappingKeyCols])];
    if (rejectBlankSentinel) {
      for (const ck of sentinelCols) {
        if (ck in rec && rec[ck].trim().toLowerCase() === "(blank)") {
          addIssue({ code: "literal_blank_sentinel", row: rowNo, column: ck, value: rec[ck] });
        }
      }
    }
    if (wildcardCheck) {
      for (const ck of sentinelCols) {
        if (ck in rec && /[*?~]/.test(rec[ck])) {
          addIssue({ code: "wildcard_character_in_key", row: rowNo, column: ck, value: rec[ck] });
        }
      }
    }
    if (key_columns.length) {
      if (key_columns.some((kc) => !(kc in rec) || rec[kc] === "")) {
        missingKeyCount++;
        addIssue({ code: "key_value_missing", row: rowNo });
      } else {
        const k = key_columns.map((kc) => rec[kc]).join("\u001f");
        if (seenKeys.has(k)) {
          duplicateKeyCount++;
          addIssue({ code: "duplicate_key", row: rowNo, first_row: seenKeys.get(k) });
        } else {
          seenKeys.set(k, rowNo);
        }
        if (ic.load_mode === "append" && existingKeysSet.size && existingKeysSet.has(k)) {
          addIssue({ code: "existing_key_overlap", row: rowNo, key: key_columns.map((kc) => rec[kc]), automatic_mode_switch: false });
        }
      }
    }
    if (periodCol && allowedPeriods.size && periodCol in rec && rec[periodCol] !== "" && !allowedPeriods.has(rec[periodCol])) {
      addIssue({ code: "period_mismatch", row: rowNo, column: periodCol, observed: rec[periodCol], expected: [...allowedPeriods].sort() });
    }
    if (entityCol && allowedEntities.size && entityCol in rec && rec[entityCol] !== "" && !allowedEntities.has(rec[entityCol])) {
      addIssue({ code: "unexpected_entity", row: rowNo, column: entityCol, value: rec[entityCol] });
    }
    if (signMultCol && signMultCol in rec && !isControl) {
      const sm = rec[signMultCol].trim();
      if (!VALID_SIGN_MULTIPLIERS.has(sm)) addIssue({ code: "invalid_sign_multiplier", row: rowNo, column: signMultCol, value: sm });
    }
    if (approvalCol && approvalCol in rec && amount_column && (rec[amount_column] || "") !== "" && rec[approvalCol].trim() === "") {
      addIssue({ code: "missing_amount_approval", row: rowNo, column: approvalCol }, "unknown");
    }
    if (isNonInput) {
      const writeAttempted = (writeFlagCol && ["true", "yes", "1"].includes(String(rec[writeFlagCol] || "").trim().toLowerCase())) || Boolean(ic.check_non_input_writes);
      if (writeAttempted) {
        addIssue({
          code: "non_input_row_write_blocked",
          row: rowNo,
          column: roleCol || consumptionCol,
          role: rowRole,
          eligible_for_owner_amount_write: false,
          preserve_history: true,
          overwrite_derived_total: false,
        });
      }
    }

    const amtParsed = amount_column && amount_column in rec && rec[amount_column] !== "" ? parseCsvScaledDecimal(rec[amount_column]) : null;
    if (amtParsed !== null) {
      if (isControl) {
        controlRowsSeen++;
        controlTotal += amtParsed;
      } else if (isAdditive) {
        detailTotal += amtParsed;
        if (eqCols.length && eqCols.every((c) => c in rec)) {
          const gtKey = JSON.stringify(eqCols.map((c) => rec[c]));
          eqSums.set(gtKey, (eqSums.get(gtKey) || 0n) + amtParsed);
        }
      }
    }
    if (rfCols && isAdditive) {
      const bcol = rfCols.beginning || "", ncol = rfCols.net_change || "", ecol = rfCols.ending || "";
      if (bcol in rec && ncol in rec && ecol in rec) {
        const bv = parseCsvScaledDecimal(rec[bcol]);
        const nv = parseCsvScaledDecimal(rec[ncol]);
        const ev = parseCsvScaledDecimal(rec[ecol]);
        if (bv !== null && nv !== null && ev !== null && bv + nv !== ev) {
          addIssue({
            code: "rollforward_conservation_mismatch",
            row: rowNo,
            beginning: formatScaledCompact(bv),
            net_change: formatScaledCompact(nv),
            ending: formatScaledCompact(ev),
            variance: formatScaledCompact(bv + nv - ev),
          });
        }
      }
    }
    if (mapping !== null && mappingKeyCols.length && mappingKeyCols.every((c) => c in rec)) {
      const missingCols = mappingKeyCols.filter((c) => rec[c] === "");
      if (missingCols.length) {
        addIssue({ code: "missing_key_component", row: rowNo, missing_key_fields: missingCols }, "unknown");
      } else {
        const mkey = mappingKeyCols.length > 1 ? mappingKeyCols.map((c) => rec[c]).join("\u001f") : rec[mappingKeyCols[0]];
        const amt = amtParsed !== null ? amtParsed : 0n;
        if (Object.hasOwn(mapping, mkey)) {
          const target = mapping[mkey];
          if (isAdditive) mappedGroups[target] = (mappedGroups[target] || 0n) + amt;
        } else {
          if (!unmappedKeys[mkey]) unmappedKeys[mkey] = { rows: [], amount: 0n };
          unmappedKeys[mkey].rows.push(rowNo);
          if (isAdditive) {
            unmappedKeys[mkey].amount += amt;
            unmappedAmt += amt;
          }
          addIssue({ code: "unmapped_value", row: rowNo, column: mappingKeyCols.join(","), value: mkey });
        }
      }
    }
  }

  if (rowCount === 0) {
    if (ic.empty_source_verdict === "INCOMPLETE") addIssue({ code: "empty_source_no_data" }, "unknown");
    else addIssue({ code: "no_data_rows" });
  }

  let roleSummary = null;
  if (roleCol && controlRowsSeen > 0) {
    const residual = controlTotal - detailTotal;
    const absRes = residual < 0n ? -residual : residual;
    const tolVal = ic.approved_residual_tolerance !== undefined && ic.approved_residual_tolerance !== null
      ? parseCsvScaledDecimal(String(ic.approved_residual_tolerance))
      : null;
    const approved = residual === 0n || (tolVal !== null && absRes <= tolVal && Boolean(ic.tolerance_approval_ref));
    if (!approved) {
      addIssue({
        code: "detail_control_residual_unapproved",
        detail_total: formatScaledCompact(detailTotal),
        control_total: formatScaledCompact(controlTotal),
        residual: formatScaledCompact(residual),
        unapproved_residual_plug_rejected: true,
      });
    }
    roleSummary = {
      detail_total: formatScaledCompact(detailTotal),
      control_total: formatScaledCompact(controlTotal),
      residual: formatScaledCompact(residual),
      control_rows_excluded_from_detail_sum: true,
      residual_approved: approved,
    };
  }

  if (eqCols.length && eqSums.size) {
    const imbalanced = [];
    for (const [gtKey, val] of [...eqSums.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
      if (val !== 0n) imbalanced.push({ group: JSON.parse(gtKey), balance: formatScaledCompact(val) });
    }
    if (imbalanced.length) addIssue({ code: "group_equilibrium_imbalance", groups: imbalanced.slice(0, 10), count: imbalanced.length });
  }

  const datasetErrors = [];
  if (ws && table_id && ws.wdata_tables?.[table_id]) {
    for (const ds of ws.wdata_tables[table_id].datasets || []) {
      for (const err of ds.import_errors || []) datasetErrors.push({ dataset_id: ds.id, ...err });
    }
  }
  const blockers = [];
  if (issueCount > 0) blockers.push({ code: "csv_or_mapping_issues", count: issueCount });
  if (datasetErrors.length) blockers.push({ code: "existing_dataset_import_errors", count: datasetErrors.length, sample: datasetErrors.slice(0, 5) });

  const numericTotals = {};
  for (const [k, v] of Object.entries(totals)) {
    numericTotals[k] = {
      total: formatScaledCompact(v.total),
      validated_nonempty_values: v.validated_nonempty_values,
      invalid_values: v.invalid_values,
      source_units: "unscaled",
      complete: v.invalid_values === 0 && invalidWidthRows === 0 && (positions.get(k)?.length || 0) === 1,
    };
  }
  const verdict = errorCount > 0 || datasetErrors.length > 0 ? "HOLD" : unknownCount > 0 ? "INCOMPLETE" : "READY";
  const out = {
    tool: "validate_data_load",
    mode,
    table_id,
    verdict,
    valid_local_screen: verdict === "READY",
    native_import_verified: false,
    csv_bytes: csvBytes,
    row_count: rowCount,
    header_matches_schema_order: orderMatches,
    key_columns,
    duplicate_key_count: duplicateKeyCount,
    missing_key_count: missingKeyCount,
    issue_count: issueCount,
    issues,
    issues_truncated: issueCount > issues.length,
    numeric_totals: numericTotals,
    unmapped_count: Object.keys(unmappedKeys).length,
    unmapped_residual_amount: formatScaledCompact(unmappedAmt),
    dataset_import_errors: datasetErrors,
    blockers,
    unverified: ["native_wdata_upload_not_executed"],
  };
  if (roleSummary !== null) out.role_summary = roleSummary;
  if (hasIc) {
    out.intake_contract_summary = {
      ...contractMeta,
      structure_status: structuralErrors === 0 && invalidWidthRows === 0 ? "PASS" : "HOLD",
      period_check: contractMeta.period_check ?? (issues.some((x) => x.code === "period_mismatch") ? "HOLD" : (periodCol && allowedPeriods.size ? "PASS" : "not_assessed")),
    };
  }
  if (mapping !== null && mappingKeyCols.length) {
    const mappedSorted = {};
    for (const k of Object.keys(mappedGroups).sort()) mappedSorted[k] = formatScaledCompact(mappedGroups[k]);
    const unmappedSorted = {};
    for (const k of Object.keys(unmappedKeys).sort()) {
      unmappedSorted[k] = { row_count: unmappedKeys[k].rows.length, sample_rows: unmappedKeys[k].rows.slice(0, 10), amount: formatScaledCompact(unmappedKeys[k].amount) };
    }
    out.mapping_summary = {
      mapping_column: mapping_column || mappingKeyCols.join("+"),
      mapped_targets: mappedSorted,
      unmapped_key_count: Object.keys(unmappedKeys).length,
      unmapped_residual_amount: formatScaledCompact(unmappedAmt),
      unmapped_keys: unmappedSorted,
    };
  }
  return out;
}

export function checkReportReadiness(args = {}) {
  const hasCallerInput =
    args.tie_outs !== undefined ||
    args.lineage_checks !== undefined ||
    args.mapping_residuals !== undefined ||
    args.document_tables !== undefined ||
    args.pagination_truncated !== undefined ||
    args.response_truncated !== undefined ||
    args.pending_operations !== undefined ||
    args.verdict_scope !== undefined ||
    args.required_dimensions !== undefined ||
    args.required_checks !== undefined ||
    args.check_results !== undefined ||
    args.documented_exceptions !== undefined ||
    args.render_checks !== undefined ||
    args.operator_checks !== undefined ||
    args.control_checks !== undefined;

  const isDemo = !hasCallerInput;
  const tieOuts = isDemo
    ? [{ id: "dept-total", reported: { value: "2100" }, supporting: [{ value: "1200" }, { value: "900" }] }]
    : args.tie_outs || [];
  const lcInput = isDemo
    ? { source_status: "COMPLETED", destination_status: "ERROR", unpublished_links: ["Operating Results!B2"], dataset_import_errors: 1, query_vs_report_delta: { Roads: { report: "1200", latest_query: "1250", delta: "-50" } } }
    : args.lineage_checks;
  const residuals = isDemo
    ? [{ account: "4999-Suspense", amount: "100.00", reason: "Unmapped department code" }]
    : args.mapping_residuals;

  const results = tieOuts.map((t, i) => ({
    id: t.id || `tie-out-${i + 1}`,
    ...evaluateTieOut(t.reported, t.supporting, t.tolerance ?? "0", t.decimal_places ?? 2),
  }));
  const passed = results.filter((r) => r.status === "passed").length;
  const failed = results.filter((r) => r.status === "failed").length;
  const not_evaluated = results.filter((r) => r.status === "not_evaluated").length;
  const holds = [];
  const unverified = [];
  if (failed) holds.push({ code: "tie_out_failed", count: failed });
  if (not_evaluated) {
    holds.push({ code: "tie_out_not_evaluated", count: not_evaluated });
    unverified.push("unevaluated_tie_out_cells");
  }

  const totals_tie = failed === 0 && not_evaluated === 0 && passed > 0;
  const calcStatus = failed > 0 || not_evaluated > 0 ? "HOLD" : passed > 0 ? "PASS" : "not_assessed";

  const mathOnlyImplicit =
    args.verdict_scope === undefined &&
    lcInput === undefined &&
    args.required_dimensions === undefined &&
    args.required_checks === undefined &&
    args.check_results === undefined &&
    args.documented_exceptions === undefined &&
    args.render_checks === undefined &&
    args.operator_checks === undefined &&
    args.control_checks === undefined &&
    !residuals?.length &&
    !args.document_tables?.length &&
    !args.pagination_truncated &&
    !args.response_truncated &&
    !args.pending_operations?.length;

  const effectiveScope = args.verdict_scope || (mathOnlyImplicit ? "math_only" : "report_readiness");

  let lineageStatus = "not_assessed";
  if (lcInput !== undefined && lcInput !== null) {
    const lc = lcInput;
    let lineageHeld = false;
    if ((lc.source_status && lc.source_status !== "COMPLETED") || (lc.destination_status && lc.destination_status !== "COMPLETED")) {
      lineageHeld = true;
      holds.push({ code: "refresh_incomplete_or_failed", source_status: lc.source_status, destination_status: lc.destination_status });
    }
    if (lc.unpublished_links?.length) {
      lineageHeld = true;
      holds.push({ code: "unpublished_links", links: lc.unpublished_links });
    }
    if (Number(lc.dataset_import_errors || 0) > 0) {
      lineageHeld = true;
      holds.push({ code: "dataset_import_errors", count: Number(lc.dataset_import_errors) });
    }
    if (lc.query_vs_report_delta && Object.keys(lc.query_vs_report_delta).length > 0) {
      lineageHeld = true;
      holds.push({ code: "stale_report_vs_query", deltas: lc.query_vs_report_delta });
    }
    if (lineageHeld) lineageStatus = "HOLD";
    else if (lc.source_status === "COMPLETED" && lc.destination_status === "COMPLETED") lineageStatus = "PASS";
    else unverified.push("lineage_status_missing");
  } else if (effectiveScope !== "math_only") {
    unverified.push("lineage_status_missing");
  }

  for (const r of residuals || []) holds.push({ code: "unmapped_residual", account: r.account, amount: r.amount });
  for (const tbl of args.document_tables || []) {
    if (tbl.linked && tbl.rest_read_empty && !tbl.export_verified) {
      holds.push({ code: "linked_table_unverified_export", table_id: tbl.id });
      unverified.push(`document_export:${tbl.id}`);
    }
  }
  if (args.pagination_truncated) {
    holds.push({ code: "pagination_truncated" });
    unverified.push("truncated_pages");
  }
  if (args.response_truncated) {
    holds.push({ code: "response_too_large" });
    unverified.push("truncated_response");
  }
  if (args.pending_operations?.length) {
    holds.push({ code: "pending_202_operations", operations: args.pending_operations });
    unverified.push("pending_operations");
  }

  const checkStatuses = {
    calculation: calcStatus,
    lineage: lineageStatus,
    reconciliation: residuals?.length ? "HOLD" : (residuals !== undefined || lineageStatus === "PASS" ? "PASS" : "not_assessed"),
    render_accessibility: "not_assessed",
    operator_release: "not_assessed",
  };

  let missingReq = [];
  let dupIds = [];
  if (args.required_checks !== undefined || args.check_results !== undefined) {
    const counts = new Map();
    for (const item of args.check_results || []) {
      const cid = String(item.id || "");
      if (!cid) continue;
      counts.set(cid, (counts.get(cid) || 0) + 1);
      if (item.has_formula === false) holds.push({ code: "hardcoded_control_pass", check_id: cid });
      else if (String(item.status || "").toUpperCase() !== "PASS") holds.push({ code: "required_check_failed", check_id: cid, status: item.status });
    }
    dupIds = [...counts.entries()].filter(([, cnt]) => cnt > 1).map(([cid]) => cid).sort();
    missingReq = (args.required_checks || []).filter((cid) => !counts.has(cid));
    if (dupIds.length) unverified.push("duplicate_check_ids");
    if (missingReq.length) unverified.push("missing_required_checks");
  }

  let ownerApprovalVerified = false;
  if (args.documented_exceptions !== undefined && args.documented_exceptions !== null) {
    let allOk = true;
    for (const exc of args.documented_exceptions) {
      if ((exc.approval_required ?? true) && !exc.owner_approval) {
        allOk = false;
        unverified.push("owner_approval_missing");
      }
    }
    ownerApprovalVerified = allOk && args.documented_exceptions.length > 0;
  }

  if (args.render_checks !== undefined && args.render_checks !== null) {
    const rc = args.render_checks;
    let renderHold = false;
    if (rc.pdf_export_ok === false) {
      renderHold = true;
      holds.push({ code: "pdf_export_failed" });
    }
    if (rc.visual_defects?.length) {
      renderHold = true;
      holds.push({ code: "render_visual_defects", defects: [...rc.visual_defects] });
    }
    if (rc.static_companion_workbook === true) {
      renderHold = true;
      holds.push({ code: "static_companion_unreconciled" });
    }
    if (Number(rc.pending_owner_confirmations || 0) > 0) {
      renderHold = true;
      holds.push({ code: "pending_owner_confirmations", count: Number(rc.pending_owner_confirmations) });
    }
    if (renderHold) checkStatuses.render_accessibility = "HOLD";
    else if (rc.export_verified === true && (rc.pdf_export_ok ?? true) === true) checkStatuses.render_accessibility = "PASS";
    else {
      checkStatuses.render_accessibility = "not_assessed";
      unverified.push("render_not_verified");
    }
  }

  if (args.operator_checks !== undefined && args.operator_checks !== null) {
    const oc = args.operator_checks;
    const sameActor = Boolean(oc.preparer_id && oc.reviewer_id && oc.preparer_id === oc.reviewer_id);
    if (oc.sole_builder_self_review === true || sameActor) {
      checkStatuses.operator_release = "HOLD";
      holds.push({ code: "independent_verification_required" });
    } else if (oc.independent_reviewer_verified === false) {
      checkStatuses.operator_release = "not_assessed";
      unverified.push("independent_reviewer_missing");
    } else if (oc.independent_reviewer_verified === true) {
      checkStatuses.operator_release = "PASS";
    }
  }

  if (args.control_checks !== undefined && args.control_checks !== null) {
    const cc = args.control_checks;
    if (cc.source_row_count === 0) unverified.push("empty_source_no_data");
    if (cc.cached_total !== undefined && cc.cached_total !== null && cc.recomputed_total !== undefined && cc.recomputed_total !== null) {
      const a = parseCsvScaledDecimal(String(cc.cached_total));
      const b = parseCsvScaledDecimal(String(cc.recomputed_total));
      if (a === null || b === null ? String(cc.cached_total) !== String(cc.recomputed_total) : a !== b) {
        holds.push({ code: "stale_cached_zero_total", cached_total: String(cc.cached_total), recomputed_total: String(cc.recomputed_total) });
      }
    }
    if (cc.hardcoded_pass_without_formula === true) holds.push({ code: "hardcoded_control_pass" });
    if (cc.source_unmatched_count !== undefined && cc.source_unmatched_count !== null &&
        cc.displayed_unmatched_count !== undefined && cc.displayed_unmatched_count !== null &&
        Number(cc.source_unmatched_count) > Number(cc.displayed_unmatched_count)) {
      holds.push({ code: "unmatched_queue_overflow", missing_rows: Number(cc.source_unmatched_count) - Number(cc.displayed_unmatched_count) });
    }
    if (cc.period_type_mismatch === true) holds.push({ code: "control_period_type_mismatch" });
  }

  if (holds.some((h) => ["stale_cached_zero_total", "unmatched_queue_overflow", "hardcoded_control_pass", "control_period_type_mismatch"].includes(h.code))) {
    checkStatuses.reconciliation = "HOLD";
  }

  for (const dim of args.required_dimensions || []) {
    if ((checkStatuses[dim] || "not_assessed") === "not_assessed") unverified.push(`dimension_not_assessed:${dim}`);
  }

  const hasPositiveCheck = totals_tie || (Boolean(args.check_results?.length) && !missingReq.length && !dupIds.length);
  const verdict = holds.length ? "HOLD" : unverified.length ? "INCOMPLETE" : hasPositiveCheck ? "READY" : "INCOMPLETE";
  const report_ready = verdict === "READY" && effectiveScope !== "math_only" && lineageStatus === "PASS";
  return {
    tool: "check_report_readiness",
    mode: isDemo ? "demo" : "caller_input",
    verdict,
    verdict_scope: effectiveScope,
    report_ready,
    owner_approval_verified: ownerApprovalVerified,
    totals_tie,
    check_statuses: checkStatuses,
    missing_required_checks: missingReq,
    duplicate_check_ids: dupIds,
    summary: { passed, failed, not_evaluated, hold_count: holds.length },
    tie_outs: results,
    holds,
    unverified,
  };
}

function evaluateOperatorEvidence(oe, holds, unverified) {
  const flags = {};
  if (oe.runbook_target && oe.sampled_target_formula && !oe.verified_input_target) {
    holds.push({ code: "input_plane_conflict", runbook_target: oe.runbook_target, sampled_target_formula: oe.sampled_target_formula, automatic_redirect: false });
    flags.automatic_redirect = false;
  }
  if (oe.proposed_routes !== undefined && oe.proposed_routes !== null) {
    if (!oe.selected_route || !oe.exercised_route) {
      unverified.push(oe.selected_route ? "route_not_exercised" : "route_proposed_only");
      flags.route_readiness = "INCOMPLETE";
      flags.deployed_connector_verified = false;
    }
    if (oe.service_route_passed === true && oe.operator_route_timed_out === true) {
      holds.push({ code: "operator_route_failed_while_service_passed" });
    }
  }
  if (oe.required_operation === "upload_and_recipient_replay") {
    if (!oe.destination_upload_observed || !oe.recipient_replay_observed) {
      unverified.push("handoff_destination_operation_incomplete");
      flags.handoff = "INCOMPLETE";
      flags.permission_change_authorized = false;
    }
  }
  if (oe.platform_test === "announced" || oe.rollback_plan === "documented") {
    const restoreOk = Boolean(oe.exact_prechange_snapshot_observed) && Boolean(oe.operator_restore_observed) && Boolean(oe.restored_output_readback);
    if (!restoreOk) {
      unverified.push("recovery_restore_unverified");
      flags.operator_recovery = "INCOMPLETE";
      flags.completed_platform_test_verified = false;
    }
  }
  if (oe.copy_mode === "copy_to_edit" && oe.wdata_bound_workbook === true) {
    holds.push({ code: "rollforward_copy_mode_conflict" });
  }
  const unchecked = oe.unchecked_copy_defaults || [];
  const confirmed = new Set(oe.confirmed_copy_options || []);
  if (unchecked.length) {
    const missingConfirm = unchecked.filter((x) => !confirmed.has(x));
    if (missingConfirm.length) holds.push({ code: "rollforward_copy_defaults_unconfirmed", unconfirmed_options: missingConfirm });
  }
  if (oe.credential_workspace_id && oe.target_workspace_id && oe.credential_workspace_id !== oe.target_workspace_id) {
    holds.push({ code: "workspace_credential_boundary_mismatch", credential_workspace_id: oe.credential_workspace_id, target_workspace_id: oe.target_workspace_id });
  }
  if (oe.connector_licensed === true && oe.connector_enabled === false) {
    holds.push({ code: "connector_not_enabled_in_workspace" });
  }
  const folders = oe.competing_upload_folders || [];
  if (folders.length > 1 && !oe.verified_upload_folder) {
    holds.push({ code: "ambiguous_upload_destination", folders: [...folders] });
  }
  return flags;
}

export function diagnoseChainFailure(args = {}) {
  const chain_id = args.chain_id || "chain-demo";
  const environment_id = args.environment_id || "environment-demo";
  const holds = [];
  const unverified = [];
  const operatorFlags = args.operator_evidence ? evaluateOperatorEvidence(args.operator_evidence, holds, unverified) : {};

  if (!args.workspace_snapshot && args.operator_evidence) {
    const verdict = holds.length ? "HOLD" : unverified.length ? "INCOMPLETE" : "READY";
    return {
      tool: "diagnose_chain_failure",
      mode: "caller_operator_evidence",
      verdict,
      chain: null,
      latest_run: null,
      holds,
      operator_flags: operatorFlags,
      rerun_gate: { safe_to_rerun_without_approval: false, requires_operator_confirmation: true, has_known_side_effects: true },
      unverified,
    };
  }

  const ws = args.workspace_snapshot || DEMO_WORKSPACE;
  const chain = ws?.chains?.[chain_id];
  if (!chain) {
    return {
      tool: "diagnose_chain_failure",
      verdict: holds.length ? "HOLD" : "INCOMPLETE",
      reason: `Chain ${chain_id} not found.`,
      holds,
      operator_flags: operatorFlags,
      unverified,
      rerun_gate: { safe_to_rerun_without_approval: false, requires_operator_confirmation: true },
    };
  }
  if (chain.environmentId !== environment_id) {
    return {
      tool: "diagnose_chain_failure",
      verdict: "HOLD",
      reason: "Environment mismatch.",
      safe_to_rerun_without_approval: false,
      holds,
      operator_flags: operatorFlags,
    };
  }
  const latest = chain.runs?.[0];
  if (!latest) {
    return { tool: "diagnose_chain_failure", mode: args.workspace_snapshot ? "caller_snapshot" : "demo", verdict: holds.length ? "HOLD" : "INCOMPLETE", reason: "No runs recorded for chain.", holds, operator_flags: operatorFlags, unverified };
  }
  if (latest.logsWithheld) unverified.push("raw_command_output_and_logs");
  const verdict = latest.state !== "completed" || holds.length ? "HOLD" : unverified.length ? "INCOMPLETE" : "READY";
  return {
    tool: "diagnose_chain_failure",
    mode: args.workspace_snapshot ? "caller_snapshot" : "demo",
    verdict,
    chain: { id: chain.id, environment_id, name: chain.name },
    latest_run: latest,
    holds,
    operator_flags: operatorFlags,
    rerun_gate: { safe_to_rerun_without_approval: false, requires_operator_confirmation: true, has_known_side_effects: Boolean(chain.hasSideEffects ?? true) },
    unverified,
  };
}

const CRC32_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    table[i] = c >>> 0;
  }
  return table;
})();

function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.byteLength; i++) {
    c = CRC32_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function findZipEocd(raw) {
  // End-Of-Central-Directory signature PK\x05\x06 must appear in the trailing 65,557 bytes.
  const start = Math.max(0, raw.byteLength - 65557);
  for (let i = raw.byteLength - 22; i >= start; i--) {
    if (raw[i] === 0x50 && raw[i + 1] === 0x4b && raw[i + 2] === 0x05 && raw[i + 3] === 0x06) return i;
  }
  return -1;
}

async function inflateRawBounded(bytes, maxBytes) {
  const ds = new DecompressionStream("deflate-raw");
  const writer = ds.writable.getWriter();
  const writePromise = writer.write(bytes).then(() => writer.close());
  const reader = ds.readable.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        throw new Error("Inflated XML entry exceeds safety bound.");
      }
      chunks.push(value);
    }
    await writePromise;
  } finally {
    reader.releaseLock();
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const c of chunks) {
    out.set(c, offset);
    offset += c.byteLength;
  }
  return out;
}

const SPREADSHEETML_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships";
const XML_NAME_RE = /^[A-Za-z_][\w.-]*(?::[A-Za-z_][\w.-]*)?$/;
const XLSX_ADDRESS_RE = /^([A-Z]+)([1-9][0-9]*)$/;
const XSTRING_RE = /_x([0-9A-Fa-f]{4})_/g;
const MAX_WORKER_CELL_SCAN = 250000;

function decodeXmlEntities(text) {
  if (!text) return text;
  if (text.includes("]]>")) throw new Error("Illegal ']]>' in XML text");
  if (!text.includes("&")) return text;
  let out = "";
  let i = 0;
  while (i < text.length) {
    const amp = text.indexOf("&", i);
    if (amp < 0) {
      out += text.slice(i);
      break;
    }
    out += text.slice(i, amp);
    const semi = text.indexOf(";", amp + 1);
    if (semi < 0) throw new Error("Unterminated XML entity reference");
    const ent = text.slice(amp + 1, semi);
    if (ent === "amp") out += "&";
    else if (ent === "lt") out += "<";
    else if (ent === "gt") out += ">";
    else if (ent === "quot") out += '"';
    else if (ent === "apos") out += "'";
    else if (/^#[0-9]+$/.test(ent)) {
      const cp = parseInt(ent.slice(1), 10);
      if (!Number.isFinite(cp) || cp <= 0 || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) {
        throw new Error(`Invalid numeric XML character reference: &${ent};`);
      }
      out += String.fromCodePoint(cp);
    } else if (/^#x[0-9a-fA-F]+$/.test(ent)) {
      const cp = parseInt(ent.slice(2), 16);
      if (!Number.isFinite(cp) || cp <= 0 || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) {
        throw new Error(`Invalid hex XML character reference: &${ent};`);
      }
      out += String.fromCodePoint(cp);
    } else {
      throw new Error(`Undefined XML entity reference: &${ent};`);
    }
    i = semi + 1;
  }
  return out;
}

function xlsxTextCodepointLength(parts) {
  let text = parts.join("");
  if (text.includes("_x")) {
    text = text.replace(XSTRING_RE, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
  }
  // Count Unicode codepoints (surrogate pairs count as 1, matching Python len()).
  let count = 0;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
      const next = text.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) i++;
    }
    count++;
  }
  return count;
}

function parseXmlAttrs(rawAttrs) {
  const attrs = {};
  const len = rawAttrs.length;
  let i = 0;
  while (i < len) {
    while (i < len && /\s/.test(rawAttrs[i])) i++;
    if (i >= len) break;
    const nameStart = i;
    while (i < len && !/[\s=]/.test(rawAttrs[i])) i++;
    const name = rawAttrs.slice(nameStart, i);
    if (!name || !XML_NAME_RE.test(name)) throw new Error(`Malformed XML attribute name: ${name}`);
    while (i < len && /\s/.test(rawAttrs[i])) i++;
    if (i >= len || rawAttrs[i] !== "=") throw new Error(`XML attribute missing '=': ${name}`);
    i++; // consume '='
    while (i < len && /\s/.test(rawAttrs[i])) i++;
    if (i >= len || (rawAttrs[i] !== '"' && rawAttrs[i] !== "'")) {
      throw new Error(`XML attribute value must be quoted: ${name}`);
    }
    const quote = rawAttrs[i++];
    const valStart = i;
    while (i < len && rawAttrs[i] !== quote) i++;
    if (i >= len) throw new Error(`Unterminated XML attribute value: ${name}`);
    const rawVal = rawAttrs.slice(valStart, i);
    i++; // consume closing quote
    if (i < len && !/\s/.test(rawAttrs[i])) throw new Error(`Missing whitespace after XML attribute: ${name}`);
    if (rawVal.includes("<")) throw new Error(`Illegal '<' in XML attribute: ${name}`);
    if (Object.hasOwn(attrs, name)) throw new Error(`Duplicate XML attribute: ${name}`);
    attrs[name] = decodeXmlEntities(rawVal);
  }
  return attrs;
}

function splitQName(name) {
  const colon = name.indexOf(":");
  if (colon < 0) return { prefix: "", local: name };
  return { prefix: name.slice(0, colon), local: name.slice(colon + 1) };
}

function scanXml(xml, handlers) {
  // Strip UTF-8 BOM if present
  let i = xml.charCodeAt(0) === 0xfeff ? 1 : 0;
  const len = xml.length;
  const stack = [];
  const nsStack = [{ xml: "http://www.w3.org/XML/1998/namespace", "": "" }];
  let rootCount = 0;
  let rootClosed = false;

  while (i < len) {
    const lt = xml.indexOf("<", i);
    if (lt < 0) {
      const trailing = xml.slice(i);
      if (stack.length === 0) {
        if (trailing.trim().length > 0) throw new Error("Unexpected character data outside XML root element");
      } else if (handlers.text) {
        handlers.text(decodeXmlEntities(trailing));
      }
      break;
    }
    if (lt > i) {
      const chunk = xml.slice(i, lt);
      if (stack.length === 0) {
        if (chunk.trim().length > 0) throw new Error("Unexpected character data outside XML root element");
      } else if (handlers.text) {
        handlers.text(decodeXmlEntities(chunk));
      }
    }
    if (xml.startsWith("<!--", lt)) {
      const end = xml.indexOf("-->", lt + 4);
      if (end < 0) throw new Error("Unterminated XML comment");
      if (xml.slice(lt + 4, end).includes("--")) throw new Error("Illegal '--' inside XML comment");
      i = end + 3;
      continue;
    }
    if (xml.startsWith("<![CDATA[", lt)) {
      if (stack.length === 0) throw new Error("CDATA section outside XML root element");
      const end = xml.indexOf("]]>", lt + 9);
      if (end < 0) throw new Error("Unterminated XML CDATA section");
      if (handlers.text) handlers.text(xml.slice(lt + 9, end));
      i = end + 3;
      continue;
    }
    if (xml.startsWith("<?", lt)) {
      const end = xml.indexOf("?>", lt + 2);
      if (end < 0) throw new Error("Unterminated XML processing instruction");
      i = end + 2;
      continue;
    }
    if (xml.startsWith("<!", lt)) {
      throw new Error("DTD/entity or unsupported XML declaration");
    }
    // Find closing '>' outside attribute quotes
    let gt = lt + 1;
    let quote = null;
    while (gt < len) {
      const ch = xml[gt];
      if (quote) {
        if (ch === quote) quote = null;
      } else if (ch === '"' || ch === "'") {
        quote = ch;
      } else if (ch === ">") {
        break;
      }
      gt++;
    }
    if (gt >= len) throw new Error("Unterminated XML tag");
    const inner = xml.slice(lt + 1, gt).trim();
    i = gt + 1;
    if (!inner) throw new Error("Empty XML tag");
    if (inner.startsWith("/")) {
      const closeName = inner.slice(1).trim();
      if (!XML_NAME_RE.test(closeName)) throw new Error(`Malformed XML closing tag </${closeName}>`);
      const frame = stack.pop();
      nsStack.pop();
      if (!frame || frame.rawName !== closeName) throw new Error(`Mismatched XML closing tag </${closeName}>`);
      if (handlers.end) handlers.end(frame.local, frame.ns, frame.rawName);
      if (stack.length === 0) rootClosed = true;
      continue;
    }
    if (stack.length === 0) {
      if (rootClosed || rootCount > 0) throw new Error("Multiple XML root elements");
      rootCount++;
    }
    const selfClosing = inner.endsWith("/");
    const body = selfClosing ? inner.slice(0, -1) : inner;
    const spaceIdx = body.search(/\s/);
    const rawName = (spaceIdx < 0 ? body : body.slice(0, spaceIdx)).trim();
    if (!XML_NAME_RE.test(rawName)) throw new Error(`Malformed XML element name: ${rawName}`);
    const attrStr = spaceIdx < 0 ? "" : body.slice(spaceIdx + 1);
    const attrs = attrStr ? parseXmlAttrs(attrStr) : {};

    // Push namespace scope
    const currentNs = { ...nsStack[nsStack.length - 1] };
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "xmlns") currentNs[""] = v;
      else if (k.startsWith("xmlns:")) currentNs[k.slice(6)] = v;
    }
    const { prefix, local } = splitQName(rawName);
    if (prefix && !Object.hasOwn(currentNs, prefix)) {
      throw new Error(`Undeclared XML namespace prefix: ${prefix}`);
    }
    const ns = currentNs[prefix] || "";
    // Verify prefixed attribute namespaces too
    for (const k of Object.keys(attrs)) {
      if (k === "xmlns" || k.startsWith("xmlns:")) continue;
      const { prefix: ap } = splitQName(k);
      if (ap && !Object.hasOwn(currentNs, ap)) {
        throw new Error(`Undeclared XML attribute namespace prefix: ${ap}`);
      }
    }

    nsStack.push(currentNs);
    if (!selfClosing) stack.push({ rawName, local, ns });
    if (handlers.start) handlers.start(local, attrs, ns, rawName);
    if (selfClosing) {
      if (handlers.end) handlers.end(local, ns, rawName);
      nsStack.pop();
      if (stack.length === 0) rootClosed = true;
    }
  }
  if (stack.length !== 0) throw new Error(`Unclosed XML tag <${stack[stack.length - 1].rawName}>`);
  if (rootCount !== 1) throw new Error("Empty or missing XML root element");
}

function normalizePosixPath(p) {
  const parts = p.split("/");
  const out = [];
  for (const seg of parts) {
    if (!seg || seg === ".") continue;
    if (seg === "..") {
      if (!out.length) return "..";
      out.pop();
    } else {
      out.push(seg);
    }
  }
  return out.join("/");
}

function decodeXmlBytes(plainBytes) {
  if (plainBytes.byteLength >= 2 && plainBytes[0] === 0xff && plainBytes[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(plainBytes);
  }
  if (plainBytes.byteLength >= 2 && plainBytes[0] === 0xfe && plainBytes[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(plainBytes);
  }
  return new TextDecoder("utf-8", { fatal: false }).decode(plainBytes);
}

function parseSharedStringLengths(xml) {
  const lengths = [];
  const stack = [];
  let length = 0;
  let fragments = [];
  scanXml(xml, {
    start(tag, _attrs, ns) {
      if (!stack.length && (tag !== "sst" || ns !== SPREADSHEETML_NS)) throw new Error("unsupported sharedStrings XML root");
      const q = `${ns}}${tag}`;
      if (q === `${SPREADSHEETML_NS}}si` && !(stack.length === 1 && stack[0] === `${SPREADSHEETML_NS}}sst`)) {
        throw new Error("shared string is not a direct sst child");
      }
      stack.push(q);
      if (q === `${SPREADSHEETML_NS}}si`) length = 0;
      else if (q === `${SPREADSHEETML_NS}}t`) fragments = [];
    },
    text(val) {
      if (stack.length && stack[stack.length - 1] === `${SPREADSHEETML_NS}}t` && !stack.includes(`${SPREADSHEETML_NS}}rPh`)) {
        fragments.push(val);
      }
    },
    end(tag, ns) {
      const q = `${ns}}${tag}`;
      if (q === `${SPREADSHEETML_NS}}t` && !stack.includes(`${SPREADSHEETML_NS}}rPh`)) length += xlsxTextCodepointLength(fragments);
      if (q === `${SPREADSHEETML_NS}}si`) lengths.push(length);
      stack.pop();
    },
  });
  return lengths;
}

function inspectWorksheetXml(xml, name, shared, totalCellsSoFar) {
  const info = {
    name,
    cell_records: 0,
    formulas: 0,
    max_row: 0,
    max_column: 0,
    rectangular_extent: 0,
    declared_dimension: null,
    max_cell_characters: 0,
    data_validations: 0,
    merged_ranges: 0,
    long_cells: [],
  };
  const stack = [];
  let columns = new Set();
  let lastRow = 0;
  let address = null;
  let kind = "n";
  let inlineLength = 0;
  let inlineFragments = [];
  let valueFragments = [];
  let sheetDataCount = 0;
  let cellCapExceeded = false;
  const T = (local) => `${SPREADSHEETML_NS}}${local}`;

  scanXml(xml, {
    start(tag, attrs, ns) {
      if (cellCapExceeded) return;
      const q = `${ns}}${tag}`;
      const parent = stack.length ? stack[stack.length - 1] : null;
      if (!stack.length && q !== T("worksheet")) throw new Error(`${name}: unsupported worksheet XML root`);
      stack.push(q);
      if (q === T("sheetData")) {
        if (stack.length !== 2 || stack[0] !== T("worksheet")) throw new Error(`${name}: sheetData has an unsupported parent`);
        sheetDataCount++;
        if (sheetDataCount > 1) throw new Error(`${name}: multiple sheetData elements`);
      } else if (q === T("row")) {
        if (stack.length !== 3 || stack[1] !== T("sheetData")) throw new Error(`${name}: row has an unsupported parent`);
      } else if (q === T("dimension")) {
        info.declared_dimension = attrs.ref ?? null;
      } else if (q === T("mergeCell")) {
        info.merged_ranges++;
      } else if (q === T("dataValidation")) {
        info.data_validations++;
      } else if (q === T("c")) {
        if (stack.length !== 4 || stack[2] !== T("row")) throw new Error(`${name}: cell has an unsupported parent`);
        if (totalCellsSoFar + info.cell_records >= MAX_WORKER_CELL_SCAN) {
          cellCapExceeded = true;
          return;
        }
        address = attrs.r || "";
        kind = attrs.t || "n";
        const m = XLSX_ADDRESS_RE.exec(address);
        if (!m) throw new Error(`${name}: cell has no supported absolute address: ${address}`);
        let col = 0;
        for (const ch of m[1]) col = col * 26 + ch.charCodeAt(0) - 64;
        const row = Number(m[2]);
        if (row < lastRow) throw new Error(`${name}: nonmonotonic row data cannot be counted uniquely`);
        if (row !== lastRow) {
          columns = new Set();
          lastRow = row;
        }
        if (columns.has(col)) throw new Error(`${name}: duplicate cell address ${address}`);
        columns.add(col);
        info.cell_records++;
        if (row > info.max_row) info.max_row = row;
        if (col > info.max_column) info.max_column = col;
        inlineLength = 0;
        valueFragments = [];
      } else if (q === T("f") && parent === T("c")) {
        info.formulas++;
      } else if (q === T("t") && address !== null) {
        inlineFragments = [];
      }
    },
    text(val) {
      if (cellCapExceeded || address === null || !stack.length) return;
      const top = stack[stack.length - 1];
      if (top === T("v")) valueFragments.push(val);
      else if (top === T("t") && !stack.includes(T("rPh"))) inlineFragments.push(val);
    },
    end(tag, ns) {
      if (cellCapExceeded) return;
      const q = `${ns}}${tag}`;
      if (q === T("t") && address !== null && !stack.includes(T("rPh"))) {
        inlineLength += xlsxTextCodepointLength(inlineFragments);
      }
      if (q === T("c") && address !== null) {
        let len = 0;
        if (kind === "s") {
          const idxStr = valueFragments.join("");
          if (!/^\d+$/.test(idxStr) || Number(idxStr) >= shared.length) {
            throw new Error(`${name}!${address}: invalid shared-string index`);
          }
          len = shared[Number(idxStr)];
        } else if (kind === "inlineStr") {
          len = inlineLength;
        } else if (kind === "str") {
          len = xlsxTextCodepointLength(valueFragments);
        } else {
          len = valueFragments.reduce((acc, s) => acc + s.length, 0);
        }
        if (len > info.max_cell_characters) info.max_cell_characters = len;
        if (len > 32767 && info.long_cells.length < 20) {
          info.long_cells.push({ cell: address, characters: len });
        }
        address = null;
      }
      stack.pop();
    },
  });
  if (cellCapExceeded) return { info, cellCapExceeded: true };
  if (sheetDataCount !== 1) throw new Error(`${name}: missing sheetData`);
  info.rectangular_extent = info.max_row * info.max_column;
  return { info, cellCapExceeded: false };
}

async function unpackXlsxZip(raw) {
  const blockers = [];
  const files = new Map();
  const eocdOffset = findZipEocd(raw);
  const hasLocalSig = raw.byteLength >= 22 && raw[0] === 0x50 && raw[1] === 0x4b && raw[2] === 0x03 && raw[3] === 0x04;
  if (!hasLocalSig || eocdOffset < 0) {
    blockers.push({ code: "package_unverified", detail: "Payload is not a complete ZIP/XLSX container (missing local header or EOCD)." });
    return { blockers, files };
  }
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  const cdCount = view.getUint16(eocdOffset + 10, true);
  const cdSize = view.getUint32(eocdOffset + 12, true);
  const cdOffset = view.getUint32(eocdOffset + 16, true);
  if (cdCount === 0xffff || cdSize === 0xffffffff || cdOffset === 0xffffffff || cdOffset + cdSize > raw.byteLength) {
    blockers.push({ code: "package_unverified", detail: "Invalid or truncated ZIP central directory." });
    return { blockers, files };
  }

  const MAX_ENTRY_INFLATE = 32 * 1024 * 1024;
  const MAX_TOTAL_INFLATE = 64 * 1024 * 1024;
  let totalInflated = 0;
  const utf8 = new TextDecoder("utf-8", { fatal: false });
  const seenNames = new Set();

  let pos = cdOffset;
  const cdEnd = cdOffset + cdSize;
  for (let idx = 0; idx < cdCount; idx++) {
    if (pos + 46 > cdEnd || view.getUint32(pos, true) !== 0x02014b50) {
      blockers.push({ code: "package_unverified", detail: "Corrupt ZIP central directory header." });
      return { blockers, files };
    }
    const method = view.getUint16(pos + 10, true);
    const expectedCrc = view.getUint32(pos + 16, true);
    const compSize = view.getUint32(pos + 20, true);
    const uncompSize = view.getUint32(pos + 24, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    const localHeaderOffset = view.getUint32(pos + 42, true);
    const nameEnd = pos + 46 + nameLen;
    if (nameEnd + extraLen + commentLen > cdEnd) {
      blockers.push({ code: "package_unverified", detail: "Truncated ZIP central directory entry." });
      return { blockers, files };
    }
    const name = utf8.decode(raw.subarray(pos + 46, nameEnd));
    pos = nameEnd + extraLen + commentLen;

    if (seenNames.has(name)) {
      blockers.push({ code: "package_unverified", detail: `Duplicate ZIP part name: ${name}` });
      return { blockers, files };
    }
    seenNames.add(name);
    if (name.endsWith("/")) continue;

    if (uncompSize > MAX_ENTRY_INFLATE || totalInflated + uncompSize > MAX_TOTAL_INFLATE) {
      blockers.push({ code: "package_unverified", detail: `ZIP entry ${name} exceeds safe inflation limit.` });
      return { blockers, files };
    }
    if (localHeaderOffset + 30 > raw.byteLength || view.getUint32(localHeaderOffset, true) !== 0x04034b50) {
      blockers.push({ code: "package_unverified", detail: `Invalid local file header for ${name}.` });
      return { blockers, files };
    }
    const localFlags = view.getUint16(localHeaderOffset + 6, true);
    const localCrc = view.getUint32(localHeaderOffset + 14, true);
    if ((localFlags & 0x08) === 0 && localCrc !== expectedCrc) {
      blockers.push({ code: "package_unverified", detail: `Local/central directory CRC-32 mismatch for ${name}.` });
      return { blockers, files };
    }
    const lNameLen = view.getUint16(localHeaderOffset + 26, true);
    const lExtraLen = view.getUint16(localHeaderOffset + 28, true);
    const dataStart = localHeaderOffset + 30 + lNameLen + lExtraLen;
    const dataEnd = dataStart + compSize;
    if (dataEnd > raw.byteLength) {
      blockers.push({ code: "package_unverified", detail: `Truncated payload for ${name}.` });
      return { blockers, files };
    }
    const payload = raw.subarray(dataStart, dataEnd);
    let plainBytes;
    if (method === 0) {
      plainBytes = payload;
    } else if (method === 8) {
      try {
        plainBytes = await inflateRawBounded(payload, Math.min(MAX_ENTRY_INFLATE, MAX_TOTAL_INFLATE - totalInflated));
      } catch (err) {
        blockers.push({ code: "package_unverified", detail: `Failed to inflate ${name}: ${err.message}` });
        return { blockers, files };
      }
    } else {
      blockers.push({ code: "package_unverified", detail: `Unsupported ZIP compression method (${method}) for ${name}.` });
      return { blockers, files };
    }
    totalInflated += plainBytes.byteLength;
    if (plainBytes.byteLength !== uncompSize) {
      blockers.push({ code: "package_unverified", detail: `Uncompressed size mismatch for ${name}.` });
      return { blockers, files };
    }
    if (crc32(plainBytes) !== expectedCrc) {
      blockers.push({ code: "package_unverified", detail: `CRC-32 checksum mismatch for ${name}.` });
      return { blockers, files };
    }
    if (/\.(xml|rels)$/i.test(name)) {
      const xmlText = decodeXmlBytes(plainBytes);
      if (/<!DOCTYPE|<!ENTITY/i.test(xmlText)) {
        blockers.push({ code: "package_unverified", detail: `DTD/ENTITY declaration detected in ${name}.` });
        return { blockers, files };
      }
      files.set(name, xmlText);
    }
  }
  return { blockers, files };
}

export async function preflightWorkbookImport(args = {}) {
  const LIMITS = { xlsx_bytes: 16 * 1024 * 1024, sheets: 1000, cells: 3000000, rows: 1048576, columns: 16384, sheet_name_characters: 100, cell_characters: 32767 };
  const useDemo = args.use_demo_sample === true || (args.xlsx_base64 === undefined && args.use_demo_sample !== false);
  if (useDemo) {
    return {
      tool: "preflight_workbook_import",
      mode: "demo",
      verdict: "READY",
      checks_complete: true,
      sheet_count: 1,
      cell_records: 6,
      formula_count: 0,
      limits: LIMITS,
      blockers: [],
      warnings: [],
      unverified: [],
      note: "Built-in sample limits summary. Pass xlsx_base64 for full workbook verification (or run the local CLI for >250k-cell workbooks).",
    };
  }
  if (typeof args.xlsx_base64 !== "string" || !args.xlsx_base64.trim()) {
    return {
      tool: "preflight_workbook_import",
      mode: "stateless_base64",
      verdict: "HOLD",
      checks_complete: false,
      limits: LIMITS,
      blockers: [{ code: "missing_workbook", detail: "Provide xlsx_base64 or set use_demo_sample=true." }],
      warnings: [],
      unverified: ["workbook_missing"],
    };
  }
  let raw;
  try {
    raw = Uint8Array.from(atob(args.xlsx_base64), (c) => c.charCodeAt(0));
  } catch {
    return { tool: "preflight_workbook_import", mode: "stateless_base64", verdict: "HOLD", checks_complete: false, blockers: [{ code: "package_unverified", detail: "Invalid base64 XLSX payload." }], warnings: [], unverified: ["package_rejected_at_container_gate"] };
  }
  const blockers = [];
  const warnings = [];
  if (raw.byteLength > LIMITS.xlsx_bytes) blockers.push({ code: "xlsx_bytes", actual: raw.byteLength, limit: LIMITS.xlsx_bytes });

  const { blockers: zipBlockers, files } = await unpackXlsxZip(raw);
  blockers.push(...zipBlockers);
  if (zipBlockers.length > 0) {
    return {
      tool: "preflight_workbook_import",
      mode: "stateless_base64",
      verdict: "HOLD",
      checks_complete: false,
      bytes: raw.byteLength,
      limits: LIMITS,
      blockers,
      warnings,
      unverified: ["package_rejected_at_container_gate"],
    };
  }

  let checksComplete = false;
  let resourceCapped = false;
  const sheetReports = [];
  let sheetCount = 0;
  let cellRecords = 0;
  let rectangularExtent = 0;
  let formulaCount = 0;

  try {
    const wbXml = files.get("xl/workbook.xml");
    if (!wbXml) throw new Error("ZIP archive does not contain xl/workbook.xml.");
    const relsXml = files.get("xl/_rels/workbook.xml.rels");
    if (!relsXml) throw new Error("ZIP archive does not contain xl/_rels/workbook.xml.rels.");

    let wbRootSeen = false;
    const sheets = [];
    scanXml(wbXml, {
      start(tag, attrs, ns) {
        if (!wbRootSeen) {
          wbRootSeen = true;
          if (tag !== "workbook" || ns !== SPREADSHEETML_NS) {
            throw new Error("unsupported workbook XML namespace");
          }
        }
        if (tag === "sheet" && ns === SPREADSHEETML_NS) {
          const rid = attrs["r:id"] ?? Object.entries(attrs).find(([k]) => k.endsWith(":id"))?.[1];
          if (attrs.name === undefined || !rid) throw new Error("sheet element missing name or relationship id");
          sheets.push({ name: attrs.name, rid });
        }
      },
    });
    if (!sheets.length) throw new Error("workbook has no sheets");

    const rels = new Map();
    let relsRootSeen = false;
    scanXml(relsXml, {
      start(tag, attrs, ns) {
        if (!relsRootSeen) {
          relsRootSeen = true;
          if (tag !== "Relationships" || ns !== PKG_REL_NS) {
            throw new Error("unsupported relationships XML root");
          }
        }
        if (tag === "Relationship" && ns === PKG_REL_NS) {
          if (!attrs.Id) throw new Error("relationship missing Id");
          if (rels.has(attrs.Id)) throw new Error("duplicate workbook relationship IDs");
          rels.set(attrs.Id, attrs);
        }
      },
    });

    const sharedXml = files.get("xl/sharedStrings.xml");
    const shared = sharedXml ? parseSharedStringLengths(sharedXml) : [];

    const seenNames = new Set();
    const seenTargets = new Set();
    for (const s of sheets) {
      if (seenNames.has(s.name)) throw new Error(`duplicate sheet name ${s.name}`);
      seenNames.add(s.name);
      const rel = rels.get(s.rid);
      if (!rel) throw new Error(`${s.name}: missing relationship ${s.rid}`);
      if (rel.TargetMode === "External" || !(rel.Type || "").endsWith("/worksheet")) {
        throw new Error(`${s.name}: sheet is not an internal worksheet`);
      }
      const target = rel.Target || "";
      const part = normalizePosixPath(target.startsWith("/") ? target.slice(1) : `xl/${target}`);
      if (!part.startsWith("xl/") || seenTargets.has(part)) {
        throw new Error(`${s.name}: unsupported or duplicate worksheet part`);
      }
      seenTargets.add(part);
      const wsXml = files.get(part);
      if (!wsXml) throw new Error(`${s.name}: missing worksheet part ${part}`);
      const { info, cellCapExceeded } = inspectWorksheetXml(wsXml, s.name, shared, cellRecords);
      if (cellCapExceeded) {
        resourceCapped = true;
        break;
      }
      sheetReports.push(info);
      cellRecords += info.cell_records;
      rectangularExtent += info.rectangular_extent;
      formulaCount += info.formulas;
      if (info.max_row > LIMITS.rows) blockers.push({ code: "rows", sheet: s.name, actual: info.max_row, limit: LIMITS.rows });
      if (info.max_column > LIMITS.columns) blockers.push({ code: "columns", sheet: s.name, actual: info.max_column, limit: LIMITS.columns });
      if (info.max_cell_characters > LIMITS.cell_characters) blockers.push({ code: "cell_characters", sheet: s.name, actual: info.max_cell_characters, limit: LIMITS.cell_characters });
      if (xlsxTextCodepointLength([s.name]) > LIMITS.sheet_name_characters) {
        blockers.push({ code: "sheet_name_characters", sheet: s.name, actual: xlsxTextCodepointLength([s.name]), limit: LIMITS.sheet_name_characters });
      }
    }
    sheetCount = sheets.length;
    if (sheetCount > LIMITS.sheets) blockers.push({ code: "sheets", actual: sheetCount, limit: LIMITS.sheets });
    if (cellRecords > LIMITS.cells) blockers.push({ code: "cells", actual: cellRecords, limit: LIMITS.cells });
    if (rectangularExtent > LIMITS.cells) warnings.push("Rectangular extent exceeds 3,000,000 cells; verify sparse allocation before import.");
    if (sheetReports.some((s) => s.merged_ranges || s.data_validations)) {
      warnings.push("Merged ranges or data validations detected; confirm importer compatibility.");
    }
    if (!resourceCapped) checksComplete = true;
  } catch (err) {
    blockers.push({ code: "package_unverified", detail: err.message });
  }

  const verdict = blockers.length > 0 ? "HOLD" : resourceCapped ? "INCOMPLETE" : checksComplete ? "READY" : "HOLD";
  return {
    tool: "preflight_workbook_import",
    mode: "stateless_base64",
    verdict,
    checks_complete: checksComplete,
    bytes: raw.byteLength,
    sheet_count: sheetCount,
    cell_records: cellRecords,
    rectangular_extent: rectangularExtent,
    formula_count: formulaCount,
    sheets: sheetReports,
    limits: LIMITS,
    blockers,
    warnings,
    unverified: resourceCapped ? ["worker_cell_scan_cap_exceeded_run_local_cli"] : [],
  };
}

export function searchWorkivaKb(args = {}) {
  const q = String(args.query || "").trim();
  if (!q) throw new Error("query must be non-empty");
  const limit = args.limit === undefined ? 5 : args.limit;
  if (!Number.isInteger(limit) || limit < 1 || limit > 12) {
    throw new Error("limit must be an integer between 1 and 12");
  }
  const tokens = [...new Set(q.toLowerCase().match(/[a-z0-9_.-]+/g) || [])];
  const scored = KB_ENTRIES.filter((e) => !args.category || e.category === args.category)
    .map((e) => {
      let score = 0;
      const t = e.title.toLowerCase();
      const s = e.summary.toLowerCase();
      const lowerTags = new Set(e.tags.map((tag) => tag.toLowerCase()));
      if (t.includes(q.toLowerCase())) score += 10;
      if (s.includes(q.toLowerCase())) score += 5;
      for (const tok of tokens) {
        if (lowerTags.has(tok)) score += 6;
        if (t.includes(tok)) score += 4;
        if (s.includes(tok)) score += 2;
      }
      return { score, entry: e };
    })
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || a.entry.id.localeCompare(b.entry.id))
    .slice(0, limit)
    .map(({ score, entry }) => ({ id: entry.id, score, category: entry.category, title: entry.title, summary: entry.summary, recovery: entry.recovery, official_url: entry.official_url }));
  return { tool: "search_workiva_kb", query: q, total_kb_entries: KB_ENTRIES.length, match_count: scored.length, matches: scored };
}

const READ_ONLY_ANNOTATIONS = {
  readOnlyHint: true,
  destructiveHint: false,
  idempotentHint: true,
  openWorldHint: false,
};

export const TOOLS = [
  {
    name: "trace_stale_value",
    title: "Find why a Workiva report value is stale",
    annotations: { ...READ_ONLY_ANNOTATIONS },
    description: "Check where a report cell stopped updating, from its published link through the data connection, Wdata query, dataset, and Chain. See which problems the evidence confirms and what still needs checking.",
    inputSchema: {
      type: "object",
      additionalProperties: false,
      properties: {
        spreadsheet_id: { type: "string", default: "spreadsheet-demo" },
        sheet_id: { type: "string", default: "sheet-demo" },
        cell: { type: "string", default: "B2" },
        workspace_snapshot: { type: "object", description: "Optional caller-supplied Workiva workspace JSON snapshot; omit to run the built-in sample workspace." },
        expected_contract: { type: "object", description: "Optional expected period, consumer_binding, and key_cardinality contract." },
      },
    },
    handler: traceStaleValue,
  },
  {
    name: "validate_data_load",
    title: "Check a CSV before loading it into Wdata",
    annotations: { ...READ_ONLY_ANNOTATIONS },
    description: "Compare a CSV with the target Wdata table before upload. See bad rows, duplicate keys, totals, unmapped amounts, and any dataset import errors in the evidence you provide.",
    inputSchema: {
      type: "object",
      additionalProperties: false,
      properties: {
        csv_text: { type: "string", description: "UTF-8 CSV text (omit to run built-in demo)." },
        columns: { type: "array", items: { type: "object" } },
        key_columns: { type: "array", items: { type: "string" } },
        mapping: { type: "object", additionalProperties: { type: "string" } },
        mapping_column: { type: "string" },
        amount_column: { type: "string" },
        table_id: { type: "string" },
        workspace_snapshot: { type: "object" },
        max_issues: { type: "integer", minimum: 1, maximum: 100, default: 50 },
        intake_contract: { type: "object", description: "Optional period, entity, incoming_types, units/sign, load_mode, row_role, equilibrium, rollforward, and mapping contracts." },
      },
    },
    handler: validateDataLoad,
  },
  {
    name: "check_report_readiness",
    title: "Check whether a Workiva report is ready",
    annotations: { ...READ_ONLY_ANNOTATIONS },
    description: "Compare reported figures with supporting schedules and check the evidence for source updates, reconciliations, exports, controls, and review. See what ties, what blocks sign-off, and what still needs proof.",
    inputSchema: {
      type: "object",
      additionalProperties: false,
      properties: {
        tie_outs: { type: "array", items: { type: "object" } },
        lineage_checks: { type: "object" },
        mapping_residuals: { type: "array", items: { type: "object" } },
        document_tables: { type: "array", items: { type: "object" } },
        pagination_truncated: { type: "boolean", default: false },
        response_truncated: { type: "boolean", default: false },
        pending_operations: { type: "array", items: { type: "string" } },
        verdict_scope: { type: "string", enum: ["math_only", "report_readiness"] },
        required_dimensions: { type: "array", items: { type: "string" } },
        required_checks: { type: "array", items: { type: "string" } },
        check_results: { type: "array", items: { type: "object" } },
        documented_exceptions: { type: "array", items: { type: "object" } },
        render_checks: { type: "object" },
        operator_checks: { type: "object" },
        control_checks: { type: "object" },
      },
    },
    handler: checkReportReadiness,
  },
  {
    name: "diagnose_chain_failure",
    title: "Find why a Workiva Chain failed",
    annotations: { ...READ_ONLY_ANNOTATIONS },
    description: "Check the latest Chain run and its environment. See which step failed, what logs or approvals you still need, and what to verify before a rerun.",
    inputSchema: {
      type: "object",
      additionalProperties: false,
      properties: {
        chain_id: { type: "string", default: "chain-demo" },
        environment_id: { type: "string", default: "environment-demo" },
        workspace_snapshot: { type: "object" },
        operator_evidence: { type: "object", description: "Optional operator handoff, rollforward copy-mode, workspace OAuth, connector enablement, and restore verification evidence." },
      },
    },
    handler: diagnoseChainFailure,
  },
  {
    name: "preflight_workbook_import",
    title: "Check an Excel workbook before Workiva import",
    annotations: { ...READ_ONLY_ANNOTATIONS },
    description: "Check an Excel workbook against Workiva Spreadsheet import limits. See which sheets or cells exceed a limit, whether the file structure passes inspection, and which workbook features to verify after import.",
    inputSchema: {
      type: "object",
      additionalProperties: false,
      properties: {
        xlsx_base64: { type: "string" },
        use_demo_sample: { type: "boolean", default: false },
      },
    },
    handler: preflightWorkbookImport,
  },
  {
    name: "search_workiva_kb",
    title: "Find Workiva rules and recovery steps",
    annotations: { ...READ_ONLY_ANNOTATIONS },
    description: "Look up public Workiva guidance for an error, data limit, or reporting question. Get matching rules, recovery steps, and links to the official documentation.",
    inputSchema: {
      type: "object",
      additionalProperties: false,
      required: ["query"],
      properties: {
        query: { type: "string" },
        category: { type: "string", enum: ["platform-api", "wdata", "documents", "spreadsheets", "chains", "reporting", "architecture"] },
        limit: { type: "integer", minimum: 1, maximum: 12, default: 5 },
      },
    },
    handler: searchWorkivaKb,
  },
];

const TOOL_MAP = new Map(TOOLS.map((t) => [t.name, t]));

// Start generated public metadata
const INSTRUCTIONS = "Lockfield for Workiva is free and read-only. It checks the snapshots, CSV text, and Excel workbooks you supply and requires no Workiva login. Use Workiva's official MCP with your authorized account to retrieve live workspace evidence, then pass the relevant evidence to Lockfield for review. READY means the checks in scope passed. HOLD means the evidence shows a problem to address. INCOMPLETE means more evidence is needed to reach a conclusion. Say what was checked, what needs attention, and what the reviewer should verify next.";

/** @typedef {{ description: string, context_description: string, message: string }} WorkflowPrompt */
/** @type {Record<string, WorkflowPrompt>} */
const WORKFLOW_PROMPTS = {
  "why-is-my-report-stale": {
    "description": "Find out why a linked figure has stopped updating.",
    "context_description": "The report, sheet, cell, and reporting period you expected.",
    "message": "Run trace_stale_value with the spreadsheet, sheet, cell, and available workspace snapshot. Include the expected reporting period or source range when you have it. Ask for missing evidence needed to identify the figure. Explain which link, data refresh, or source record accounts for the stale figure, and what still needs checking."
  },
  "check-wdata-csv": {
    "description": "Catch row, key, and mapping problems before loading a CSV into Wdata.",
    "context_description": "The target table, file, key columns, or totals to check.",
    "message": "Run validate_data_load with the CSV text, target Wdata column definitions, and any supplied key or mapping rules. Ask for the file and table definitions if they are missing. Explain which rows need correction, how the totals reconcile, and which amounts remain unmapped."
  },
  "check-close-readiness": {
    "description": "Review the tie-outs and other evidence needed before report sign-off.",
    "context_description": "The report, close period, supporting schedules, or sign-off checks.",
    "message": "Run check_report_readiness with the reported amounts, supporting schedules, and any available evidence for links, reconciliations, exports, controls, and approvals. Ask for the report and supporting amounts if they are missing. State which figures tie, what blocks review or release, and what evidence is still needed. Name the scope of the checks."
  },
  "triage-failed-chain": {
    "description": "Identify a failed Chain step and what to confirm before retrying.",
    "context_description": "The Chain, environment, run details, or error message.",
    "message": "Run diagnose_chain_failure with the Chain and environment identifiers, the available workspace snapshot, and any operator evidence. Ask for the run and environment if they are missing. Explain what failed, which logs or settings to check, and what the operator needs to confirm before retrying. Leave the rerun to the operator."
  },
  "preflight-excel-import": {
    "description": "Check an Excel file for problems before uploading it to Workiva Spreadsheets.",
    "context_description": "The workbook to check and any sheets of particular concern.",
    "message": "Run preflight_workbook_import with the supplied Excel workbook. Use file_path for a local file or xlsx_base64 for the hosted server. Ask for the workbook if it is missing. Explain any size, sheet, cell, or file-structure blockers and name the formulas or layout the reviewer should verify after import."
  },
  "workiva-quick-demo": {
    "description": "Try the six checks using built-in sample data and a public Workiva help topic.",
    "context_description": "A reporting problem you want the demo to focus on.",
    "message": "Use the built-in example data. Run trace_stale_value, validate_data_load, check_report_readiness, and diagnose_chain_failure with empty arguments. Run preflight_workbook_import with use_demo_sample set to true and search_workiva_kb with the query 'Workiva connection refresh status'. Summarize each finding in plain reporting terms and explain why tied totals can still leave the sample report on hold."
  }
};

const DISCOVERY = {
  "name": "Lockfield for Workiva",
  "version": "1.3.0",
  "description": "Find stale Workiva figures, check data and Excel files before import, and see what is holding up a report or Chain.",
  "endpoint": "https://lockfield.co/mcp",
  "transport": "streamable-http",
  "homepage": "https://lockfield.co/workiva-plugin/",
  "documentation": "https://lockfield.co/workiva-plugin/help/",
  "quickstart": "https://lockfield.co/workiva-plugin/help/#quickstart",
  "privacy_policy": "https://lockfield.co/privacy/",
  "privacyPolicy": "https://lockfield.co/privacy/",
  "health": "https://lockfield.co/health",
  "auth": "none",
  "stateless": true,
  "repository": "https://github.com/dbett4/lockfield-workiva",
  "verification": {
    "tool": "check_report_readiness",
    "arguments": {},
    "expectedVerdict": "HOLD"
  },
  "install": {
    "claude_code": {
      "mcp": "claude mcp add --transport http lockfield https://lockfield.co/mcp",
      "plugin": [
        "/plugin marketplace add dbett4/lockfield-workiva",
        "/plugin install lockfield-workiva@lockfield"
      ]
    },
    "codex": {
      "mcp": "codex mcp add lockfield --url https://lockfield.co/mcp",
      "plugin": [
        "codex plugin marketplace add dbett4/lockfield-workiva",
        "codex plugin add lockfield-workiva@lockfield"
      ]
    },
    "cursor": "cursor://anysphere.cursor-deeplink/mcp/install?name=lockfield&config=eyJ1cmwiOiJodHRwczovL2xvY2tmaWVsZC5jby9tY3AifQ%3D%3D",
    "vscode": "vscode:mcp/install?%7B%22name%22%3A%22lockfield%22%2C%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Flockfield.co%2Fmcp%22%7D",
    "skills": [
      "npx skills add https://github.com/dbett4/lockfield-workiva",
      "gh skill install dbett4/lockfield-workiva"
    ]
  },
  "tools": [
    "trace_stale_value",
    "validate_data_load",
    "check_report_readiness",
    "diagnose_chain_failure",
    "preflight_workbook_import",
    "search_workiva_kb"
  ],
  "prompts": [
    "why-is-my-report-stale",
    "check-wdata-csv",
    "check-close-readiness",
    "triage-failed-chain",
    "preflight-excel-import",
    "workiva-quick-demo"
  ],
  "downloads": {
    "package": "https://lockfield.co/downloads/lockfield-workiva-v1.tar.gz",
    "skills": "https://lockfield.co/downloads/lockfield-workiva-skills-v1.tar.gz",
    "plugin_zip": "https://lockfield.co/downloads/lockfield-workiva-plugin-v1.zip"
  }
};
// End generated public metadata

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version",
};

function jsonResp(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...CORS } });
}

export async function handleRequest(request) {
  const url = new URL(request.url);
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (request.method === "GET" && url.pathname === "/health") {
    return jsonResp({ status: "ok", name: "lockfield-workiva", version: VERSION, tool_count: TOOLS.length, stateless: true, auth: "none" });
  }
  if (request.method === "GET" && url.pathname === "/.well-known/mcp.json") {
    return jsonResp(DISCOVERY);
  }
  if (request.method === "GET" && url.pathname === "/mcp") {
    return new Response(JSON.stringify({ error: "method_not_allowed", detail: "Use POST /mcp for MCP Streamable HTTP requests." }), {
      status: 405,
      headers: { "Content-Type": "application/json", Allow: "POST, OPTIONS", ...CORS },
    });
  }
  if (request.method === "POST" && url.pathname === "/mcp") {
    let req;
    try {
      req = await request.json();
    } catch {
      return jsonResp({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Invalid JSON" } }, 400);
    }
    if (!req || typeof req !== "object" || Array.isArray(req)) {
      return jsonResp({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request: expected JSON object" } }, 400);
    }
    const { id = null, method, params = {} } = req;
    if (method === "notifications/initialized") {
      return new Response(null, { status: 202, headers: CORS });
    }
    if (method === "initialize") {
      return jsonResp({
        jsonrpc: "2.0",
        id,
        result: {
          protocolVersion: PROTOCOL_VERSION,
          capabilities: { tools: { listChanged: false }, prompts: { listChanged: false } },
          serverInfo: { name: "lockfield-workiva", version: VERSION },
          instructions: INSTRUCTIONS,
        },
      });
    }
    if (method === "ping") return jsonResp({ jsonrpc: "2.0", id, result: {} });
    if (method === "tools/list") {
      return jsonResp({
        jsonrpc: "2.0",
        id,
        result: {
          tools: TOOLS.map(({ name, title, description, inputSchema, annotations }) => ({ name, title, description, inputSchema, annotations })),
        },
      });
    }
    if (method === "prompts/list" || method === "prompts/get") {
      if (params !== null && (typeof params !== "object" || Array.isArray(params))) {
        return jsonResp({ jsonrpc: "2.0", id, error: { code: -32602, message: "Invalid params: expected JSON object" } });
      }
      if (method === "prompts/list") {
        const prompts = Object.entries(WORKFLOW_PROMPTS).map(([name, prompt]) => ({
          name,
          description: prompt.description,
          arguments: [{ name: "context", description: prompt.context_description, required: false }],
        }));
        return jsonResp({ jsonrpc: "2.0", id, result: { prompts } });
      }
      const { name, arguments: args = {} } = params ?? {};
      if (typeof name !== "string" || !Object.hasOwn(WORKFLOW_PROMPTS, name)) {
        return jsonResp({ jsonrpc: "2.0", id, error: { code: -32602, message: "Unknown workflow prompt" } });
      }
      if (
        args === null || typeof args !== "object" || Array.isArray(args)
        || Object.keys(args).some((key) => key !== "context")
        || (Object.hasOwn(args, "context") && typeof args.context !== "string")
      ) {
        return jsonResp({
          jsonrpc: "2.0", id,
          error: { code: -32602, message: "Prompt arguments must contain only optional text context" },
        });
      }
      const prompt = WORKFLOW_PROMPTS[name];
      const text = prompt.message + (args.context ? `\n\nContext from the user\n${args.context}` : "");
      return jsonResp({
        jsonrpc: "2.0", id,
        result: { description: prompt.description, messages: [{ role: "user", content: { type: "text", text } }] },
      });
    }
    if (method === "tools/call") {
      const tool = TOOL_MAP.get(params?.name);
      if (!tool) return jsonResp({ jsonrpc: "2.0", id, result: { content: [{ type: "text", text: JSON.stringify({ error: `Unknown tool: ${params?.name}` }) }], isError: true } });
      try {
        const rawArgs = params?.arguments;
        const args = rawArgs === undefined || rawArgs === null ? {} : rawArgs;
        if (typeof args !== "object" || Array.isArray(args)) {
          throw new Error("Tool arguments must be a JSON object.");
        }
        const schema = tool.inputSchema || {};
        const props = schema.properties || {};
        if (schema.additionalProperties === false) {
          const allowed = Object.keys(props).sort();
          const unknown = Object.keys(args).filter((k) => !Object.prototype.hasOwnProperty.call(props, k)).sort();
          if (unknown.length > 0) {
            throw new Error(`Unknown argument(s) for ${tool.name}: ${unknown.join(", ")}. Allowed properties: ${allowed.join(", ")}.`);
          }
        }
        const missingReq = (schema.required || []).filter(
          (r) => !Object.prototype.hasOwnProperty.call(args, r) || args[r] === undefined || args[r] === null
        );
        if (missingReq.length > 0) {
          throw new Error(`Missing required argument(s) for ${tool.name}: ${missingReq.join(", ")}.`);
        }
        const output = await tool.handler(args);
        return jsonResp({ jsonrpc: "2.0", id, result: { content: [{ type: "text", text: JSON.stringify(output, null, 2) }], structuredContent: output, isError: false } });
      } catch (err) {
        return jsonResp({ jsonrpc: "2.0", id, result: { content: [{ type: "text", text: JSON.stringify({ error: err.message }) }], isError: true } });
      }
    }
    return jsonResp({ jsonrpc: "2.0", id, error: { code: -32601, message: `Method not found: ${method}` } });
  }
  return jsonResp({ error: "not_found" }, 404);
}

export default { fetch: handleRequest };
