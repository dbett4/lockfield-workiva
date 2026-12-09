import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import { crc32, deflateRawSync } from "node:zlib";

const { handleRequest, TOOLS } = await import(
  process.env.WORKIVA_WORKER_MODULE
    ? pathToFileURL(process.env.WORKIVA_WORKER_MODULE).href
    : "../src/index.mjs"
);

const workflows = {
  "why-is-my-report-stale": "trace_stale_value",
  "check-wdata-csv": "validate_data_load",
  "check-close-readiness": "check_report_readiness",
  "triage-failed-chain": "diagnose_chain_failure",
  "preflight-excel-import": "preflight_workbook_import",
  "workiva-quick-demo": "search_workiva_kb",
};

function makeZip(entries) {
  const localParts = [];
  const cdParts = [];
  let offset = 0;
  for (const { name, data, compress = true, crcOverride } of entries) {
    const nameBuf = Buffer.from(name, "utf8");
    const rawBuf = Buffer.from(data, "utf8");
    const compBuf = compress ? deflateRawSync(rawBuf) : rawBuf;
    const method = compress ? 8 : 0;
    const crc = crcOverride !== undefined ? crcOverride : crc32(rawBuf);

    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0);
    lh.writeUInt16LE(20, 4);
    lh.writeUInt16LE(method, 8);
    lh.writeUInt32LE(crc >>> 0, 14);
    lh.writeUInt32LE(compBuf.length, 18);
    lh.writeUInt32LE(rawBuf.length, 22);
    lh.writeUInt16LE(nameBuf.length, 26);
    localParts.push(lh, nameBuf, compBuf);

    const cd = Buffer.alloc(46);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    cd.writeUInt16LE(20, 6);
    cd.writeUInt16LE(method, 10);
    cd.writeUInt32LE(crc >>> 0, 16);
    cd.writeUInt32LE(compBuf.length, 20);
    cd.writeUInt32LE(rawBuf.length, 24);
    cd.writeUInt16LE(nameBuf.length, 28);
    cd.writeUInt32LE(offset, 42);
    cdParts.push(cd, nameBuf);

    offset += lh.length + nameBuf.length + compBuf.length;
  }
  const cdBuf = Buffer.concat(cdParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(cdBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...localParts, cdBuf, eocd]).toString("base64");
}

async function rpc(method, params = {}, id = 1) {
  const req = new Request("https://lockfield.co/mcp", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
  });
  const res = await handleRequest(req);
  assert.equal(res.status, 200);
  return res.json();
}

test("GET /health and /.well-known/mcp.json", async () => {
  const h = await handleRequest(new Request("https://lockfield.co/health"));
  assert.equal(h.status, 200);
  const hJson = await h.json();
  assert.equal(hJson.version, "1.3.0");
  assert.equal(hJson.tool_count, 6);
  assert.equal(hJson.stateless, true);

  const wk = await handleRequest(new Request("https://lockfield.co/.well-known/mcp.json"));
  assert.equal(wk.status, 200);
  const wkJson = await wk.json();
  assert.equal(wkJson.version, "1.3.0");
  assert.equal(wkJson.auth, "none");
  assert.equal(wkJson.endpoint, "https://lockfield.co/mcp");
  assert.deepEqual(wkJson.tools, TOOLS.map((tool) => tool.name));
  assert.deepEqual(wkJson.prompts, Object.keys(workflows));

  const badArg = await rpc("tools/call", {
    name: "validate_data_load",
    arguments: {
      csv_text: "period,amt\nFY2025,10\n",
      period_column: "period",
      intended_period: "FY2026",
    },
  });
  assert.equal(badArg.result.isError, true);
  assert.match(badArg.result.content[0].text, /Unknown argument/);
});

test("MCP initialize, notification 202, non-object -32600, and tools/list", async () => {
  const init = await rpc("initialize");
  assert.equal(init.result.serverInfo.name, "lockfield-workiva");
  assert.equal(init.result.protocolVersion, "2025-03-26");
  assert.deepEqual(init.result.capabilities, { tools: { listChanged: false }, prompts: { listChanged: false } });
  assert.match(init.result.instructions, /READY.*HOLD.*INCOMPLETE/);

  const notif = await handleRequest(new Request("https://lockfield.co/mcp", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }),
  }));
  assert.equal(notif.status, 202);
  assert.equal(await notif.text(), "");

  const bad = await handleRequest(new Request("https://lockfield.co/mcp", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "[]",
  }));
  assert.equal(bad.status, 400);
  const badJson = await bad.json();
  assert.equal(badJson.error.code, -32600);

  const list = await rpc("tools/list");
  assert.equal(list.result.tools.length, 6);
  assert.deepEqual(list.result.tools.map((t) => t.name), TOOLS.map((t) => t.name));
  for (const t of list.result.tools) {
    assert.ok(typeof t.title === "string" && t.title.length > 0, `missing title on ${t.name}`);
    assert.deepEqual(t.annotations, {
      readOnlyHint: true,
      destructiveHint: false,
      idempotentHint: true,
      openWorldHint: false,
    });
  }

  const getMcp = await handleRequest(new Request("https://lockfield.co/mcp", { method: "GET" }));
  assert.equal(getMcp.status, 405);
  assert.equal(getMcp.headers.get("Allow"), "POST, OPTIONS");
});

test("MCP clients can list and use all six workflows with optional context", async () => {
  const { result: { prompts } } = await rpc("prompts/list");
  assert.deepEqual(prompts.map(({ name }) => name), Object.keys(workflows));
  for (const { name, description, arguments: args } of prompts) {
    assert.equal(args[0].name, "context");
    assert.equal(args[0].required, false);

    const base = await rpc("prompts/get", { name });
    assert.equal(base.result.description, description);
    const [message] = base.result.messages;
    assert.equal(message.role, "user");
    assert.equal(message.content.type, "text");
    assert.ok(message.content.text.includes(workflows[name]));

    const context = "December close, operating report";
    const scoped = await rpc("prompts/get", { name, arguments: { context } });
    assert.ok(scoped.result.messages[0].content.text.endsWith(context));
  }

  for (const params of [
    { name: "missing" },
    { name: "constructor" },
    { name: "check-wdata-csv", arguments: { context: 17 } },
    { name: "check-wdata-csv", arguments: { unknown: "text" } },
    { name: "check-wdata-csv", arguments: null },
    [],
  ]) {
    assert.equal((await rpc("prompts/get", params)).error.code, -32602);
  }
});

test("all 6 compound tools run zero-auth demo and enforce HOLD invariants", async () => {
  const t1 = await rpc("tools/call", { name: "trace_stale_value", arguments: {} });
  assert.equal(t1.result.structuredContent.verdict, "HOLD");
  assert.ok(t1.result.structuredContent.root_causes.some((c) => c.code === "connection_refresh_not_complete"));

  const t2 = await rpc("tools/call", { name: "validate_data_load", arguments: {} });
  assert.equal(t2.result.structuredContent.verdict, "HOLD");

  const t3 = await rpc("tools/call", { name: "check_report_readiness", arguments: {} });
  assert.equal(t3.result.structuredContent.totals_tie, true);
  assert.equal(t3.result.structuredContent.verdict, "HOLD");

  const t4 = await rpc("tools/call", { name: "diagnose_chain_failure", arguments: {} });
  assert.equal(t4.result.structuredContent.verdict, "HOLD");
  assert.equal(t4.result.structuredContent.rerun_gate.safe_to_rerun_without_approval, false);

  const t5 = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { use_demo_sample: true } });
  assert.equal(t5.result.structuredContent.verdict, "READY");

  const t6 = await rpc("tools/call", { name: "search_workiva_kb", arguments: { query: "202 pagination 429" } });
  assert.ok(t6.result.structuredContent.match_count >= 2);
});

test("exact BigInt decimal math & unrounded tolerance parity", async () => {
  const res = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: {
      tie_outs: [
        { id: "large-precision", reported: { value: "100000000000000000000.03" }, supporting: [{ value: "100000000000000000000.01" }, { value: "0.02" }] },
      ],
    },
  });
  assert.equal(res.result.structuredContent.verdict, "READY");
  assert.equal(res.result.structuredContent.tie_outs[0].difference, "0.00");

  // Regression: reported 1.01 vs 1.00 with tolerance 0.005 MUST fail (no upward rounding of tolerance)
  const tolRes = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: {
      tie_outs: [{ id: "tol-check", reported: { value: "1.01" }, supporting: [{ value: "1" }], tolerance: "0.005" }],
    },
  });
  assert.equal(tolRes.result.structuredContent.verdict, "HOLD");
  assert.equal(tolRes.result.structuredContent.tie_outs[0].status, "failed");
});

test("cross-family verifier regression gates: zero false READY in Worker", async () => {
  // 1. 4-byte PK\x03\x04 MUST be HOLD (not READY)
  const pk4 = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: btoa("PK\x03\x04") } });
  assert.equal(pk4.result.structuredContent.verdict, "HOLD");

  // 2. CSV unterminated quote, duplicate headers, invalid date, missing schema
  const unterm = await rpc("tools/call", { name: "validate_data_load", arguments: { csv_text: 'a\n"unclosed', columns: [{ name: "a", type: "string" }] } });
  assert.equal(unterm.result.structuredContent.verdict, "HOLD");

  const dupHdr = await rpc("tools/call", { name: "validate_data_load", arguments: { csv_text: "a,a\n1,2\n", columns: [{ name: "a", type: "integer" }] } });
  assert.equal(dupHdr.result.structuredContent.verdict, "HOLD");

  const badDate = await rpc("tools/call", { name: "validate_data_load", arguments: { csv_text: "d\n2026-02-30\n", columns: [{ name: "d", type: "date" }] } });
  assert.equal(badDate.result.structuredContent.verdict, "HOLD");

  const noSchema = await rpc("tools/call", { name: "validate_data_load", arguments: { csv_text: "a\n1\n" } });
  assert.equal(noSchema.result.structuredContent.verdict, "INCOMPLETE");

  // 3. Tied totals + query_vs_report_delta MUST be HOLD
  const drift = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: {
      tie_outs: [{ id: "t1", reported: { value: "100" }, supporting: [{ value: "100" }] }],
      lineage_checks: { query_vs_report_delta: { Roads: { report: "100", latest_query: "120" } } },
    },
  });
  assert.equal(drift.result.structuredContent.verdict, "HOLD");

  // 4. Cell with no connection/query MUST be INCOMPLETE (never READY)
  const noLin = await rpc("tools/call", {
    name: "trace_stale_value",
    arguments: {
      spreadsheet_id: "s1",
      sheet_id: "sh1",
      cell: "A1",
      workspace_snapshot: { spreadsheets: { s1: { sheets: { sh1: { cells: [{ cell: "A1", calculatedValue: 10 }] } } } } },
    },
  });
  assert.equal(noLin.result.structuredContent.verdict, "INCOMPLETE");

  // 5. Compressed (DEFLATE) DTD XLSX MUST return HOLD (not INCOMPLETE or READY)
  const compressedDtd = makeZip([
    {
      name: "xl/workbook.xml",
      data: '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><workbook/>',
      compress: true,
    },
  ]);
  const dtdRes = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: compressedDtd } });
  assert.equal(dtdRes.result.structuredContent.verdict, "HOLD");
  assert.ok(dtdRes.result.structuredContent.blockers.some((b) => /DTD\/ENTITY/i.test(b.detail)));

  // 6. Full valid compressed XLSX completes all XML checks and returns READY
  const NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
  const REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
  const PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships";
  const WS_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet";
  const makeValidXlsx = (sheetXml, { sheetName = "Sheet1", sharedXml = null } = {}) => {
    const entries = [
      {
        name: "xl/workbook.xml",
        data: `<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="${NS}" xmlns:r="${REL}"><sheets><sheet name="${sheetName}" sheetId="1" r:id="rId1"/></sheets></workbook>`,
      },
      {
        name: "xl/_rels/workbook.xml.rels",
        data: `<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="${PKG_REL}"><Relationship Id="rId1" Type="${WS_TYPE}" Target="worksheets/sheet1.xml"/></Relationships>`,
      },
      { name: "xl/worksheets/sheet1.xml", data: sheetXml },
    ];
    if (sharedXml) entries.push({ name: "xl/sharedStrings.xml", data: sharedXml });
    return makeZip(entries);
  };

  const cleanXlsx = makeValidXlsx(
    `<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="${NS}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>1250</v></c></row></sheetData></worksheet>`,
    { sharedXml: `<?xml version="1.0" encoding="UTF-8"?><sst xmlns="${NS}"><si><t>Roads</t></si></sst>` }
  );
  const cleanRes = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: cleanXlsx } });
  assert.equal(cleanRes.result.structuredContent.verdict, "READY");
  assert.equal(cleanRes.result.structuredContent.checks_complete, true);
  assert.equal(cleanRes.result.structuredContent.cell_records, 2);
  assert.equal(cleanRes.result.structuredContent.blockers.length, 0);

  // 6b. 33,000-character cell MUST return HOLD (cell_characters)
  const longCellXlsx = makeValidXlsx(
    `<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="${NS}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>${"x".repeat(33000)}</t></is></c></row></sheetData></worksheet>`
  );
  const longRes = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: longCellXlsx } });
  assert.equal(longRes.result.structuredContent.verdict, "HOLD");
  assert.ok(longRes.result.structuredContent.blockers.some((b) => b.code === "cell_characters"));

  // 6c. 101-character sheet name MUST return HOLD (sheet_name_characters)
  const longNameXlsx = makeValidXlsx(
    `<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="${NS}"><sheetData/></worksheet>`,
    { sheetName: "S".repeat(101) }
  );
  const longNameRes = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: longNameXlsx } });
  assert.equal(longNameRes.result.structuredContent.verdict, "HOLD");
  assert.ok(longNameRes.result.structuredContent.blockers.some((b) => b.code === "sheet_name_characters"));

  // 6d. Duplicate cell address MUST return HOLD
  const dupCellXlsx = makeValidXlsx(
    `<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="${NS}"><sheetData><row r="1"><c r="A1"><v>1</v></c><c r="A1"><v>2</v></c></row></sheetData></worksheet>`
  );
  const dupCellRes = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: dupCellXlsx } });
  assert.equal(dupCellRes.result.structuredContent.verdict, "HOLD");

  // 7. Corrupted ZIP CRC-32 MUST return HOLD
  const badCrcXlsx = makeZip([
    {
      name: "xl/workbook.xml",
      data: `<?xml version="1.0"?><workbook xmlns="${NS}"><sheets><sheet name="Sheet1" sheetId="1"/></sheets></workbook>`,
      compress: true,
      crcOverride: 0xdeadbeef,
    },
  ]);
  const badCrcRes = await rpc("tools/call", { name: "preflight_workbook_import", arguments: { xlsx_base64: badCrcXlsx } });
  assert.equal(badCrcRes.result.structuredContent.verdict, "HOLD");
  assert.ok(badCrcRes.result.structuredContent.blockers.some((b) => /CRC-32/i.test(b.detail)));
});

test("Workiva evidence and approval requirements in Worker", async () => {
  // Missing declared table dependency MUST be INCOMPLETE with missing_dependencies
  const depRes = await rpc("tools/call", {
    name: "trace_stale_value",
    arguments: {
      spreadsheet_id: "s1",
      sheet_id: "sh1",
      cell: "B2",
      workspace_snapshot: {
        spreadsheets: { s1: { sheets: { sh1: { cells: [{ cell: "B2", label: "Roads", calculatedValue: 100, linkPublished: true, source: { dataConnectionId: "c1", queryId: "q1" } }] } } } },
        connections: { c1: { connectionId: "c1", lastRun: { sourceStatus: "COMPLETED", destinationStatus: "COMPLETED" } } },
        queries: { q1: { id: "q1", dependencies: [{ tableId: "t1" }, { tableId: "t2" }], latest_job: { status: "COMPLETED", rows: [{ department: "Roads", actual: 100 }] } } },
        wdata_tables: { t1: { id: "t1", datasets: [] } },
      },
    },
  });
  assert.equal(depRes.result.structuredContent.verdict, "INCOMPLETE");
  assert.deepEqual(depRes.result.structuredContent.missing_dependencies, ["t2"]);

  // Explicit empty lineage_checks: {} MUST return INCOMPLETE (never READY)
  const absLin = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: { tie_outs: [{ id: "t1", reported: { value: "10" }, supporting: [{ value: "10" }] }], lineage_checks: {} },
  });
  assert.equal(absLin.result.structuredContent.verdict, "INCOMPLETE");
  assert.equal(absLin.result.structuredContent.report_ready, false);

  // Explicit detail vs control + literal (blank) sentinel + rollforward conservation
  const csvGate = await rpc("tools/call", {
    name: "validate_data_load",
    arguments: {
      csv_text: "entity,role,beg,chg,end,amt\n(blank),DETAIL,10,5,14,14\nE1,CONTROL_TOTAL,0,0,0,50\n",
      columns: [
        { name: "entity", type: "string", required: true },
        { name: "role", type: "string", required: true },
        { name: "beg", type: "decimal", required: true },
        { name: "chg", type: "decimal", required: true },
        { name: "end", type: "decimal", required: true },
        { name: "amt", type: "decimal", required: true },
      ],
      key_columns: ["entity"],
      amount_column: "amt",
      intake_contract: { row_role_column: "role", rollforward_columns: { beginning: "beg", net_change: "chg", ending: "end" } },
    },
  });
  const codes = new Set(csvGate.result.structuredContent.issues.map((i) => i.code));
  assert.equal(csvGate.result.structuredContent.verdict, "HOLD");
  assert.ok(codes.has("literal_blank_sentinel"));
  assert.ok(codes.has("rollforward_conservation_mismatch"));
  assert.ok(codes.has("detail_control_residual_unapproved"));

  // Rollforward copy defaults + disabled connector + workspace OAuth mismatch -> HOLD
  const opGate = await rpc("tools/call", {
    name: "diagnose_chain_failure",
    arguments: {
      operator_evidence: {
        copy_mode: "copy_to_edit",
        wdata_bound_workbook: true,
        unchecked_copy_defaults: ["collected_values"],
        credential_workspace_id: "WS_A",
        target_workspace_id: "WS_B",
        connector_licensed: true,
        connector_enabled: false,
      },
    },
  });
  const holdCodes = new Set(opGate.result.structuredContent.holds.map((h) => h.code));
  assert.equal(opGate.result.structuredContent.verdict, "HOLD");
  assert.ok(holdCodes.has("rollforward_copy_mode_conflict"));
  assert.ok(holdCodes.has("workspace_credential_boundary_mismatch"));
  assert.ok(holdCodes.has("connector_not_enabled_in_workspace"));

  // Adversarial hardening regressions (NB-02, NB-03, NB-04, NB-06):
  const wsPad = await rpc("tools/call", {
    name: "validate_data_load",
    arguments: { csv_text: "e,a\nE1, 100 \n", columns: [{ name: "e", type: "string" }, { name: "a", type: "decimal" }] },
  });
  assert.equal(wsPad.result.structuredContent.verdict, "HOLD");

  const sub12 = await rpc("tools/call", {
    name: "validate_data_load",
    arguments: {
      csv_text: "e,a\nE1,1e-13\n",
      columns: [{ name: "e", type: "string" }, { name: "a", type: "decimal" }],
      amount_column: "a",
      intake_contract: { equilibrium_group_columns: ["e"] },
    },
  });
  assert.equal(sub12.result.structuredContent.verdict, "HOLD");

  const exp150 = await rpc("tools/call", {
    name: "validate_data_load",
    arguments: { csv_text: "e,a\nE1,1e150\n", columns: [{ name: "e", type: "string" }, { name: "a", type: "decimal" }] },
  });
  assert.equal(exp150.result.structuredContent.verdict, "READY");

  const partLin = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: { tie_outs: [{ id: "t1", reported: { value: "10" }, supporting: [{ value: "10" }] }], lineage_checks: { source_status: "COMPLETED" } },
  });
  assert.equal(partLin.result.structuredContent.verdict, "INCOMPLETE");
  assert.ok(partLin.result.structuredContent.unverified.includes("lineage_status_missing"));
});

test("Worker schemas define array items and enforce preflight, decimal, and KB bounds", async () => {
  const list = await rpc("tools/list");
  for (const tool of list.result.tools) {
    for (const [prop, spec] of Object.entries(tool.inputSchema.properties || {})) {
      if (spec.type === "array") {
        assert.ok(spec.items && typeof spec.items === "object", `${tool.name}.${prop} must define items`);
      }
    }
  }

  const emptyXlsx = await rpc("tools/call", {
    name: "preflight_workbook_import",
    arguments: { xlsx_base64: "", use_demo_sample: false },
  });
  assert.equal(emptyXlsx.result.structuredContent.verdict, "HOLD");

  const zeroPlaces = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: { tie_outs: [{ id: "z", reported: { value: "100" }, supporting: [{ value: "100" }], decimal_places: 0 }] },
  });
  assert.equal(zeroPlaces.result.structuredContent.tie_outs[0].reported, "100");

  const widePlaces = await rpc("tools/call", {
    name: "check_report_readiness",
    arguments: { tie_outs: [{ id: "w", reported: { value: "100" }, supporting: [{ value: "100" }], decimal_places: 14 }] },
  });
  assert.equal(widePlaces.result.structuredContent.tie_outs[0].reported, "100.00000000000000");

  const badLimit = await rpc("tools/call", { name: "search_workiva_kb", arguments: { query: "429", limit: 0 } });
  assert.equal(badLimit.result.isError, true);

  const mixedCaseTag = await rpc("tools/call", { name: "search_workiva_kb", arguments: { query: "destinationStatus", limit: 3 } });
  assert.equal(mixedCaseTag.result.structuredContent.matches[0].id, "wdata-refresh-destination-status");
  assert.equal(mixedCaseTag.result.structuredContent.matches[0].score, 27);
});
