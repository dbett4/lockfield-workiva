"""Streaming local/in-memory XLSX import preflight against official Workiva limits."""

from __future__ import annotations

import base64
import hashlib
import io
import pathlib
import posixpath
import re
import time
import zipfile
from typing import Any
from xml.etree import ElementTree as ET
from xml.parsers import expat

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
TAG = NS + "}"
LIMITS: dict[str, int] = {
    "xlsx_bytes": 16 * 1024 * 1024,
    "sheets": 1_000,
    "cells": 3_000_000,
    "rows": 1_048_576,
    "columns": 16_384,
    "sheet_name_characters": 100,
    "cell_characters": 32_767,
}
SOURCES = [
    "https://support.workiva.com/hc/en-us/articles/9304473934612-Spreadsheet-feature-limits",
    "https://support.workiva.com/hc/en-us/articles/360035643172-Create-or-import-a-spreadsheet",
]
ADDRESS_RE = re.compile(r"([A-Z]+)([1-9][0-9]*)\Z")
XSTRING_RE = re.compile(r"_x([0-9A-Fa-f]{4})_")
SURROGATES_RE = re.compile("([\ud800-\udbff])([\udc00-\udfff])")


def _text_length(parts: list[str]) -> int:
    text = "".join(parts)
    if "_x" in text:
        text = XSTRING_RE.sub(lambda m: chr(int(m[1], 16)), text)
        text = SURROGATES_RE.sub(
            lambda m: chr(0x10000 + ((ord(m[1]) - 0xD800) << 10) + ord(m[2]) - 0xDC00),
            text,
        )
    return len(text)


def _safe_parser() -> expat.XMLParserType:
    parser = expat.ParserCreate(namespace_separator="}")

    def _no_dtd(*_args: Any) -> None:
        raise ValueError("DTD/entity declarations are unsupported in an XLSX part")

    parser.StartDoctypeDeclHandler = _no_dtd
    parser.EntityDeclHandler = _no_dtd
    return parser


def _stream_part(package: zipfile.ZipFile, part: str, parser: expat.XMLParserType) -> None:
    with package.open(part) as handle:
        for block in iter(lambda: handle.read(256 * 1024), b""):
            parser.Parse(block, False)
        parser.Parse(b"", True)


def _small_xml(package: zipfile.ZipFile, part: str) -> ET.Element:
    payload = package.read(part)
    parser = _safe_parser()
    parser.Parse(payload, True)
    return ET.fromstring(payload)


def _shared_string_lengths(package: zipfile.ZipFile) -> list[int]:
    if "xl/sharedStrings.xml" not in package.namelist():
        return []
    lengths: list[int] = []
    stack: list[str] = []
    length = 0
    fragments: list[str] = []
    parser = _safe_parser()

    def start(name: str, _attrs: dict[str, str]) -> None:
        nonlocal length, fragments
        if not stack and name != TAG + "sst":
            raise ValueError("unsupported sharedStrings XML root")
        if name == TAG + "si" and stack != [TAG + "sst"]:
            raise ValueError("shared string is not a direct sst child")
        stack.append(name)
        if name == TAG + "si":
            length = 0
        elif name == TAG + "t":
            fragments = []

    def text(value: str) -> None:
        if stack and stack[-1] == TAG + "t" and TAG + "rPh" not in stack:
            fragments.append(value)

    def end(name: str) -> None:
        nonlocal length
        if name == TAG + "t" and TAG + "rPh" not in stack:
            length += _text_length(fragments)
        if name == TAG + "si":
            lengths.append(length)
        stack.pop()

    parser.StartElementHandler = start
    parser.CharacterDataHandler = text
    parser.EndElementHandler = end
    _stream_part(package, "xl/sharedStrings.xml", parser)
    return lengths


def _inspect_sheet(package: zipfile.ZipFile, part: str, name: str, shared: list[int]) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": name,
        "cell_records": 0,
        "formulas": 0,
        "max_row": 0,
        "max_column": 0,
        "rectangular_extent": 0,
        "declared_dimension": None,
        "max_cell_characters": 0,
        "data_validations": 0,
        "merged_ranges": 0,
        "long_cells": [],
    }
    stack: list[str] = []
    columns: set[int] = set()
    last_row = 0
    address: str | None = None
    kind = "n"
    inline_length = 0
    inline_fragments: list[str] = []
    value_fragments: list[str] = []
    sheet_data_count = 0
    parser = _safe_parser()

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal address, kind, inline_length, inline_fragments, value_fragments, last_row, columns, sheet_data_count
        parent = stack[-1] if stack else None
        if not stack and tag != TAG + "worksheet":
            raise ValueError(f"{name}: unsupported worksheet XML root")
        stack.append(tag)
        if tag == TAG + "sheetData":
            if stack != [TAG + "worksheet", TAG + "sheetData"]:
                raise ValueError(f"{name}: sheetData has an unsupported parent")
            sheet_data_count += 1
            if sheet_data_count > 1:
                raise ValueError(f"{name}: multiple sheetData elements")
        elif tag == TAG + "row":
            if stack != [TAG + "worksheet", TAG + "sheetData", TAG + "row"]:
                raise ValueError(f"{name}: row has an unsupported parent")
        elif tag == TAG + "dimension":
            info["declared_dimension"] = attrs.get("ref")
        elif tag == TAG + "mergeCell":
            info["merged_ranges"] += 1
        elif tag == TAG + "dataValidation":
            info["data_validations"] += 1
        elif tag == TAG + "c":
            if stack != [TAG + "worksheet", TAG + "sheetData", TAG + "row", TAG + "c"]:
                raise ValueError(f"{name}: cell has an unsupported parent")
            address = attrs.get("r", "")
            kind = attrs.get("t", "n")
            match = ADDRESS_RE.fullmatch(address)
            if not match:
                raise ValueError(f"{name}: cell has no supported absolute address: {address!r}")
            col = 0
            for letter in match[1]:
                col = col * 26 + ord(letter) - 64
            row = int(match[2])
            if row < last_row:
                raise ValueError(f"{name}: nonmonotonic row data cannot be counted uniquely")
            if row != last_row:
                columns, last_row = set(), row
            if col in columns:
                raise ValueError(f"{name}: duplicate cell address {address}")
            columns.add(col)
            info["cell_records"] += 1
            info["max_row"] = max(info["max_row"], row)
            info["max_column"] = max(info["max_column"], col)
            inline_length, value_fragments = 0, []
        elif tag == TAG + "f" and parent == TAG + "c":
            info["formulas"] += 1
        elif tag == TAG + "t" and address is not None:
            inline_fragments = []

    def text(value: str) -> None:
        if address is None or not stack:
            return
        if stack[-1] == TAG + "v":
            value_fragments.append(value)
        elif stack[-1] == TAG + "t" and TAG + "rPh" not in stack:
            inline_fragments.append(value)

    def end(tag: str) -> None:
        nonlocal address, inline_length
        if tag == TAG + "t" and address is not None and TAG + "rPh" not in stack:
            inline_length += _text_length(inline_fragments)
        if tag == TAG + "c" and address is not None:
            if kind == "s":
                idx_str = "".join(value_fragments)
                if not idx_str.isdigit() or int(idx_str) >= len(shared):
                    raise ValueError(f"{name}!{address}: invalid shared-string index")
                length = shared[int(idx_str)]
            elif kind == "inlineStr":
                length = inline_length
            elif kind == "str":
                length = _text_length(value_fragments)
            else:
                length = sum(map(len, value_fragments))
            info["max_cell_characters"] = max(info["max_cell_characters"], length)
            if length > LIMITS["cell_characters"] and len(info["long_cells"]) < 20:
                info["long_cells"].append({"cell": address, "characters": length})
            address = None
        stack.pop()

    parser.StartElementHandler = start
    parser.CharacterDataHandler = text
    parser.EndElementHandler = end
    _stream_part(package, part, parser)
    if sheet_data_count != 1:
        raise ValueError(f"{name}: missing sheetData")
    info["rectangular_extent"] = info["max_row"] * info["max_column"]
    return info


def inspect_xlsx_bytes(raw: bytes, *, label: str = "<memory>.xlsx") -> dict[str, Any]:
    """Stream-inspect XLSX bytes against official Workiva spreadsheet limits."""
    started = time.perf_counter()
    result: dict[str, Any] = {
        "source": label,
        "verdict": "HOLD",
        "checks_complete": False,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "limits": dict(LIMITS),
        "sources": list(SOURCES),
        "sheets": [],
        "blockers": [],
        "warnings": [],
        "external_calls": 0,
        "limitations": (
            "Local XLSX structure/capacity preflight only. Passing does not prove "
            "Workiva formula compatibility, native import success, or financial approval."
        ),
    }
    if len(raw) > LIMITS["xlsx_bytes"]:
        result["blockers"].append({"code": "xlsx_bytes", "actual": len(raw), "limit": LIMITS["xlsx_bytes"]})
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            entries = package.namelist()
            if len(entries) != len(set(entries)):
                raise ValueError("duplicate ZIP part names")
            workbook = _small_xml(package, "xl/workbook.xml")
            if workbook.tag != "{" + NS + "}workbook":
                raise ValueError("unsupported workbook XML namespace")
            rels_root = _small_xml(package, "xl/_rels/workbook.xml.rels")
            if rels_root.tag != "{" + PKG_REL + "}Relationships":
                raise ValueError("unsupported relationships XML namespace")
            rel_elems = [r for r in rels_root if r.tag == "{" + PKG_REL + "}Relationship"]
            rels = {r.attrib["Id"]: r for r in rel_elems}
            if len(rels) != len(rel_elems):
                raise ValueError("duplicate workbook relationship IDs")
            sheets = list(workbook.iter("{" + NS + "}sheet"))
            if not sheets:
                raise ValueError("workbook has no sheets")
            shared = _shared_string_lengths(package)
            names: set[str] = set()
            targets: set[str] = set()
            for sheet in sheets:
                sname = sheet.attrib["name"]
                if sname in names:
                    raise ValueError(f"duplicate sheet name {sname!r}")
                names.add(sname)
                rel = rels[sheet.attrib["{" + REL + "}id"]]
                if rel.attrib.get("TargetMode") == "External" or not rel.attrib.get("Type", "").endswith("/worksheet"):
                    raise ValueError(f"{sname}: sheet is not an internal worksheet")
                target = rel.attrib["Target"]
                part = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
                if not part.startswith("xl/") or part in targets:
                    raise ValueError(f"{sname}: unsupported or duplicate worksheet part")
                targets.add(part)
                info = _inspect_sheet(package, part, sname, shared)
                result["sheets"].append(info)
                for field, lim_key in (("max_row", "rows"), ("max_column", "columns"), ("max_cell_characters", "cell_characters")):
                    if info[field] > LIMITS[lim_key]:
                        result["blockers"].append({"code": lim_key, "sheet": sname, "actual": info[field], "limit": LIMITS[lim_key]})
                if len(sname) > LIMITS["sheet_name_characters"]:
                    result["blockers"].append({"code": "sheet_name_characters", "sheet": sname, "actual": len(sname), "limit": LIMITS["sheet_name_characters"]})
            result["sheet_count"] = len(sheets)
            result["cell_records"] = sum(s["cell_records"] for s in result["sheets"])
            result["rectangular_extent"] = sum(s["rectangular_extent"] for s in result["sheets"])
            result["formula_count"] = sum(s["formulas"] for s in result["sheets"])
            for field, lim_key in (("sheet_count", "sheets"), ("cell_records", "cells")):
                if result[field] > LIMITS[lim_key]:
                    result["blockers"].append({"code": lim_key, "actual": result[field], "limit": LIMITS[lim_key]})
            if result["rectangular_extent"] > LIMITS["cells"]:
                result["warnings"].append("Rectangular extent exceeds 3,000,000 cells; verify sparse allocation before import.")
            if any(s["merged_ranges"] or s["data_validations"] for s in result["sheets"]):
                result["warnings"].append("Merged ranges or data validations detected; confirm importer compatibility.")
            result["checks_complete"] = True
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, expat.ExpatError, ET.ParseError) as exc:
        result["blockers"].append({"code": "package_unverified", "detail": str(exc)})
    result["verdict"] = "READY" if result["checks_complete"] and not result["blockers"] else "HOLD"
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return result


def inspect_xlsx(file_path: str | None = None, *, xlsx_base64: str | None = None) -> dict[str, Any]:
    """Inspect either a local .xlsx path or base64-encoded XLSX payload."""
    if file_path and xlsx_base64:
        raise ValueError("Provide either file_path or xlsx_base64, not both.")
    if xlsx_base64:
        try:
            raw = base64.b64decode(xlsx_base64, validate=True)
        except Exception as exc:
            raise ValueError(f"Invalid base64 XLSX payload: {exc}") from exc
        return inspect_xlsx_bytes(raw, label="<base64>.xlsx")
    if not file_path:
        raise ValueError("Provide file_path or xlsx_base64.")
    path = pathlib.Path(file_path)
    if not path.is_file() or path.suffix.casefold() != ".xlsx":
        raise ValueError("file_path must name an existing local .xlsx file.")
    return inspect_xlsx_bytes(path.read_bytes(), label=str(path.name))
