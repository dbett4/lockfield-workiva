"""Exact-decimal arithmetic for reporting tie-outs and rollforwards.

Zero binary floats. Rejects blanks, dashes, spreadsheet errors (#REF!, #N/A),
malformed grouping, and raw uncalculated formulas as explicit `not_evaluated`.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Any, Iterable

SCALES: dict[str, Decimal] = {
    "units": Decimal(1),
    "thousands": Decimal(1000),
    "millions": Decimal(1000000),
}
_NUMBER = re.compile(r"-?(?:\d{1,30}|\d{1,3}(?:,\d{3}){1,9})(?:\.\d{1,12})?\Z")


def parse_number(value: Any, scale: str = "units") -> Decimal:
    """Parse a strict reporting number into base-unit Decimal."""
    if scale not in SCALES:
        raise ValueError(f"unsupported scale: {scale!r}")
    if (
        isinstance(value, bool)
        or isinstance(value, (datetime, date))
        or not isinstance(value, (str, int, float, Decimal))
    ):
        raise ValueError("missing or unsupported numeric value")
    text = str(value).strip()
    if not text or text.startswith("=") or text.startswith("#"):
        raise ValueError("missing, formula, or error cell value")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1].strip()
    if not _NUMBER.fullmatch(text):
        raise ValueError(f"malformed numeric value: {value!r}")
    try:
        with localcontext() as ctx:
            ctx.prec = 80
            return Decimal(text.replace(",", "")) * SCALES[scale]
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid decimal: {value!r}") from exc


def evaluate_tie_out(
    reported_spec: dict[str, Any],
    supporting_specs: Iterable[dict[str, Any]],
    *,
    tolerance: str | Decimal = "0",
    decimal_places: int = 2,
) -> dict[str, Any]:
    """Evaluate one tie-out or rollforward with exact Decimal arithmetic."""
    try:
        tol = parse_number(tolerance, "units")
        if tol < 0:
            raise ValueError("tolerance must be non-negative")
    except ValueError as exc:
        return {"status": "not_evaluated", "reason": f"invalid tolerance: {exc}"}

    try:
        rep_raw = parse_number(
            reported_spec.get("value"),
            reported_spec.get("scale", "units"),
        )
    except ValueError as exc:
        return {
            "status": "not_evaluated",
            "reason": f"reported value unavailable: {exc}",
            "source_ref": reported_spec.get("ref"),
        }

    terms: list[tuple[Decimal, str]] = []
    for idx, item in enumerate(supporting_specs):
        sign = item.get("sign", "add")
        if sign not in ("add", "subtract"):
            return {
                "status": "not_evaluated",
                "reason": f"supporting[{idx}] invalid sign: {sign!r}",
                "source_ref": item.get("ref"),
            }
        try:
            val = parse_number(item.get("value"), item.get("scale", "units"))
        except ValueError as exc:
            return {
                "status": "not_evaluated",
                "reason": f"supporting[{idx}] unavailable: {exc}",
                "source_ref": item.get("ref"),
            }
        terms.append((val, sign))

    with localcontext() as ctx:
        ctx.prec = 80
        quantum = Decimal(1).scaleb(-decimal_places)
        reported_q = rep_raw.quantize(quantum, rounding=ROUND_HALF_UP)
        raw_sum = sum(
            (val if sign == "add" else -val for val, sign in terms),
            Decimal(0),
        )
        expected_q = raw_sum.quantize(quantum, rounding=ROUND_HALF_UP)
        diff = reported_q - expected_q
        status = "passed" if abs(diff) <= tol else "failed"
        return {
            "status": status,
            "reported": format(reported_q, "f"),
            "expected": format(expected_q, "f"),
            "difference": format(diff, "f"),
            "tolerance": format(tol.quantize(quantum, rounding=ROUND_HALF_UP), "f"),
        }
