"""Built-in zero-credential synthetic Workiva workspace fixtures (Riverton sample).

Strictly fictional data — zero client names, credentials, or private URLs.
Includes realistic Workiva failure traps so users and evaluators can test every
compound tool in < 60 seconds without Workiva credentials.
"""

from __future__ import annotations

import copy
import io
import zipfile
from typing import Any

DEMO_WORKSPACES: dict[str, dict[str, Any]] = {
    "riverton-demo": {
        "workspace_id": "demo-workspace",
        "workspace_name": "Riverton Synthetic Operating Report (Demo)",
        "mode": "demo",
        "spreadsheets": {
            "spreadsheet-demo": {
                "id": "spreadsheet-demo",
                "name": "Synthetic Operating Report",
                "revision": "1",
                "sheets": {
                    "sheet-demo": {
                        "id": "sheet-demo",
                        "name": "Operating Results",
                        "values": {
                            "A1:B3": [["Department", "Actual"], ["Roads", 1200], ["Parks", 900]],
                            "B2": [[1200]],
                            "B3": [[900]],
                        },
                        "cells": [
                            {
                                "cell": "B2",
                                "row": 1,
                                "column": 1,
                                "label": "Roads Actual",
                                "value": 1200,
                                "calculatedValue": 1200,
                                "linkPublished": False,
                                "lastPublishedAt": "2026-09-28T18:00:00Z",
                                "source": {
                                    "dataConnectionId": "connection-demo",
                                    "queryId": "query-demo",
                                },
                            },
                            {
                                "cell": "B3",
                                "row": 2,
                                "column": 1,
                                "label": "Parks Actual",
                                "value": 900,
                                "calculatedValue": 900,
                                "linkPublished": True,
                                "lastPublishedAt": "2026-09-29T06:00:00Z",
                                "source": {
                                    "dataConnectionId": "connection-demo",
                                    "queryId": "query-demo",
                                },
                            },
                        ],
                    }
                },
            }
        },
        "documents": {
            "document-demo": {
                "id": "document-demo",
                "name": "Synthetic Quarterly Narrative",
                "revision": "1",
                "sections": [{"id": "section-demo", "name": "Operations"}],
                "tables": [
                    {
                        "id": "content-table-demo",
                        "name": "Department Results",
                        "linked": True,
                        "rest_read_empty": False,
                        "export_verified": True,
                        "cells": [
                            {"row": 0, "column": 0, "value": "Department"},
                            {"row": 0, "column": 1, "value": "Actual"},
                            {"row": 1, "column": 0, "value": "Roads"},
                            {"row": 1, "column": 1, "value": 1200},
                            {"row": 2, "column": 0, "value": "Parks"},
                            {"row": 2, "column": 1, "value": 900},
                        ],
                    }
                ],
            }
        },
        "wdata_tables": {
            "table-demo": {
                "id": "table-demo",
                "name": "Synthetic Department Actuals",
                "version": 2,
                "datasetUpdated": "2026-09-30T06:00:00Z",
                "columns": [
                    {"name": "department", "type": "string", "required": True},
                    {"name": "actual", "type": "integer", "required": True},
                ],
                "datasets": [
                    {
                        "id": "dataset-demo",
                        "tableId": "table-demo",
                        "name": "synthetic-actuals.csv",
                        "status": "IMPORTED",
                        "numRecords": 2,
                        "updated": "2026-09-30T06:00:00Z",
                        "import_errors": [
                            {
                                "id": "error-demo",
                                "code": 1101,
                                "lineNumber": 3,
                                "message": "Synthetic wrong type on input row.",
                                "created": "2026-09-30T06:00:00Z",
                            }
                        ],
                    }
                ],
            }
        },
        "queries": {
            "query-demo": {
                "id": "query-demo",
                "name": "Synthetic Department Actuals Query",
                "queryText": "SELECT department, actual FROM table_demo",
                "historyRevision": 3,
                "dependencies": [{"tableId": "table-demo"}],
                "updated": "2026-09-30T06:00:00Z",
                "latest_job": {
                    "id": "query-result-demo",
                    "status": "COMPLETED",
                    "updated": "2026-09-30T06:05:00Z",
                    "rows": [
                        {"department": "Roads", "actual": 1250},
                        {"department": "Parks", "actual": 950},
                    ],
                },
            }
        },
        "connections": {
            "connection-demo": {
                "connectionId": "connection-demo",
                "name": "Synthetic Actuals to Report",
                "sourceType": "query",
                "sourceId": "query-demo",
                "destinationId": "spreadsheet-demo",
                "lastRunJobId": "refresh-demo-stale",
                "lastRun": {
                    "jobId": "refresh-demo-stale",
                    "sourceStatus": "COMPLETED",
                    "destinationStatus": "ERROR",
                    "updated": "2026-09-29T06:00:00Z",
                    "error": "Synthetic source schema changed.",
                },
                "chainId": "chain-demo",
                "environmentId": "environment-demo",
            }
        },
        "chains": {
            "chain-demo": {
                "id": "chain-demo",
                "environmentId": "environment-demo",
                "name": "Synthetic Daily Actuals Refresh",
                "disabled": False,
                "hasSideEffects": False,
                "updated_at": "2026-09-30T05:00:00Z",
                "runs": [
                    {
                        "id": "run-demo-failed",
                        "chainId": "chain-demo",
                        "envId": "environment-demo",
                        "state": "failed",
                        "startAt": "2026-09-30T06:00:00Z",
                        "endAt": "2026-09-30T06:00:05Z",
                        "failingNode": "Refresh Wdata Connection",
                        "resultText": "Synthetic source connection rejected a command.",
                        "logsWithheld": True,
                    }
                ],
            }
        },
        "report_readiness_demo": {
            "report_id": "spreadsheet-demo",
            "report_name": "Riverton Q3 Operating Summary (Demo)",
            "tie_outs": [
                {
                    "id": "dept-total",
                    "label": "Total Operating Actuals",
                    "reported": {"value": "2100", "ref": "Operating Results!B4"},
                    "supporting": [
                        {"value": "1200", "ref": "Operating Results!B2"},
                        {"value": "900", "ref": "Operating Results!B3"},
                    ],
                }
            ],
            "lineage_checks": {
                "connection_id": "connection-demo",
                "source_status": "COMPLETED",
                "destination_status": "ERROR",
                "unpublished_links": ["Operating Results!B2"],
                "dataset_import_errors": 1,
                "query_vs_report_delta": {"Roads": {"report": "1200", "latest_query": "1250", "delta": "-50"}},
            },
            "mapping_residuals": [
                {"account": "4999-Suspense", "amount": "100.00", "reason": "Unmapped department code"}
            ],
        },
    }
}

DEMO_CSV_SAMPLE = "department,actual\nRoads,1250\nParks,950\n"
DEMO_SCHEMA_SAMPLE = [
    {"name": "department", "type": "string", "required": True},
    {"name": "actual", "type": "integer", "required": True},
]
DEMO_MAPPING_SAMPLE = {"Roads": "Public Works", "Parks": "Community Services"}


def get_demo_workspace(workspace_id: str = "riverton-demo") -> dict[str, Any]:
    if workspace_id not in DEMO_WORKSPACES:
        raise ValueError(f"Unknown demo workspace {workspace_id!r}. Available: {sorted(DEMO_WORKSPACES)}")
    return copy.deepcopy(DEMO_WORKSPACES[workspace_id])


def build_sample_xlsx_bytes(
    *,
    sheet_name: str = "Operating Results",
    rows: list[list[Any]] | None = None,
    inject_dtd: bool = False,
    long_cell_chars: int = 0,
) -> bytes:
    """Build a minimal valid (or deliberately defective) XLSX in memory for tests and demos."""
    rows = rows or [["Department", "Actual"], ["Roads", 1250], ["Parks", 950]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>",
        )
        row_xml: list[str] = []
        for r_idx, row in enumerate(rows, start=1):
            cells_xml: list[str] = []
            for c_idx, val in enumerate(row, start=1):
                col_letter = chr(64 + c_idx)
                ref = f"{col_letter}{r_idx}"
                if isinstance(val, (int, float)):
                    cells_xml.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
                else:
                    s = str(val)
                    if r_idx == 2 and c_idx == 1 and long_cell_chars > 0:
                        s = "X" * long_cell_chars
                    cells_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{s}</t></is></c>')
            row_xml.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')
        doctype = '<!DOCTYPE worksheet [<!ENTITY xxe "bad">]>' if inject_dtd else ""
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            f'<?xml version="1.0" encoding="UTF-8"?>{doctype}'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(row_xml)}</sheetData>'
            "</worksheet>",
        )
    return buf.getvalue()
