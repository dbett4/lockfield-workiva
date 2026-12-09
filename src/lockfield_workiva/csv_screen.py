"""Deterministic exact-decimal CSV schema, key, intake-contract, and mapping-residual validation."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

MAX_CSV_BYTES = 262_144
MAX_ROWS = 2_000
MAX_COLUMNS = 64
MAX_FIELD_CHARS = 8_192
TYPE_ALIASES = {"text": "string", "float": "decimal", "number": "decimal", "int": "integer", "bool": "boolean"}
SUPPORTED_TYPES = frozenset({"string", "integer", "decimal", "boolean", "date", "timestamp"})
INTEGER_RE = re.compile(r"^[+-]?[0-9]+$")
DECIMAL_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
TIMESTAMP_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})$"
)
VALID_SIGN_MULTIPLIERS = frozenset({"1", "+1", "-1"})


class ValidationError(ValueError):
    """Structured argument or input error."""


def _normalize_schema(columns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS:
        raise ValidationError("Supply between 1 and 64 explicit schema columns.")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for col in columns:
        if not isinstance(col, dict):
            raise ValidationError("Each schema column must be an object with name and type.")
        name, kind = col.get("name"), col.get("type")
        if not isinstance(name, str) or not name.strip() or len(name) > 128 or any(c in name for c in "\x00\r\n"):
            raise ValidationError("Schema column names must be non-empty single-line strings.")
        if name in seen:
            raise ValidationError(f"Duplicate schema column name: {name!r}")
        if not isinstance(kind, str) or not kind.strip() or len(kind) > 64:
            raise ValidationError(f"Column {name!r} requires a bounded type string.")
        req = col.get("required", False)
        if type(req) is not bool:
            raise ValidationError(f"Column {name!r} required flag must be a boolean.")
        seen.add(name)
        k = kind.strip().lower()
        out.append({"name": name, "type": TYPE_ALIASES.get(k, k), "required": req})
    return out


def _parse_num(value: str, kind: str) -> Decimal | None:
    expr = INTEGER_RE if kind == "integer" else DECIMAL_RE
    if not expr.fullmatch(value) or len(value) > 1024:
        return None
    try:
        num = Decimal(value)
        parts = num.as_tuple()
        if not num.is_finite() or len(parts.digits) > 512 or abs(parts.exponent) > 512:
            return None
        return num
    except (InvalidOperation, ValueError):
        return None


def _check_value(value: str, kind: str) -> bool | None:
    if kind == "string":
        return True
    if kind in {"integer", "decimal"}:
        return _parse_num(value, kind) is not None
    if kind == "boolean":
        return value in {"true", "false"}
    if kind == "date":
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return False
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            return False
    if kind == "timestamp":
        if not TIMESTAMP_RE.fullmatch(value):
            return False
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return True
        except ValueError:
            return False
    return None


def _norm_type(t: str) -> str:
    k = str(t or "").strip().lower()
    return TYPE_ALIASES.get(k, k)


def _apply_header_contracts(
    ic: dict[str, Any],
    schema: list[dict[str, Any]],
    positions: dict[str, list[int]],
    add_issue: Any,
) -> dict[str, Any]:
    """Evaluate table-level period, type, unit, sign, load-mode, and mapping preflight contracts."""
    meta: dict[str, Any] = {}
    schema_types = {c["name"]: c["type"] for c in schema}

    # Period contract (structure pass preserved separately if structure_only=True)
    if ic.get("period_required"):
        intended = ic.get("intended_period")
        allowed_p = ic.get("allowed_periods")
        if (intended is None or intended == "") and not allowed_p:
            add_issue("period_contract_absent", row=1, severity="unknown", period_check="not_assessed")
            meta["period_check"] = "not_assessed"

    # Incoming type contract vs explicit Wdata schema (prevents silent integer/text coercion)
    incoming_types = ic.get("incoming_types") or {}
    for col_name, raw_in_type in incoming_types.items():
        if col_name in schema_types:
            expected_t = schema_types[col_name]
            observed_t = _norm_type(raw_in_type)
            if observed_t != expected_t:
                add_issue(
                    "import_type_mismatch",
                    row=1,
                    column=col_name,
                    expected_type=expected_t,
                    incoming_type=observed_t,
                    silent_key_coercion=False,
                )

    # Excel date-serial / range-text coercion detector (e.g. "4-5" silently stored as 46117)
    for col_name, rule in (ic.get("date_serial_coercion_checks") or {}).items():
        expected_pat = rule.get("expected_pattern")
        observed_vals = rule.get("observed_values") or []
        for raw_val in observed_vals:
            s = str(raw_val)
            if INTEGER_RE.fullmatch(s) and 20000 <= int(s) <= 80000:
                if not expected_pat or not re.fullmatch(expected_pat, s):
                    add_issue(
                        "date_serial_key_coercion",
                        row=1,
                        column=col_name,
                        observed=s,
                        expected_pattern=expected_pat,
                        silent_key_coercion=False,
                    )

    # Units contract
    exp_u = ic.get("expected_units")
    obs_u = ic.get("observed_units")
    if ic.get("units_required") and (not exp_u or not obs_u):
        add_issue("units_not_specified", severity="unknown")
    elif exp_u and obs_u and str(exp_u).lower() != str(obs_u).lower():
        add_issue("unit_scale_mismatch", expected_units=exp_u, observed_units=obs_u)

    # Sign convention contract
    exp_s = ic.get("expected_sign_convention")
    obs_s = ic.get("observed_sign_convention")
    if ic.get("sign_required") and (not exp_s or not obs_s):
        add_issue("sign_convention_not_specified", severity="unknown")
    elif exp_s and obs_s and str(exp_s).lower() != str(obs_s).lower():
        add_issue("sign_convention_mismatch", expected_sign_convention=exp_s, observed_sign_convention=obs_s)

    # Load mode contracts: append overlap/coverage vs replace exact dataset boundary
    load_mode = ic.get("load_mode")
    if load_mode == "append":
        overlap_req = bool(ic.get("overlap_check_required", True))
        if ic.get("existing_scope_complete") is False and overlap_req:
            add_issue(
                "append_existing_scope_incomplete",
                severity="unknown",
                overlap_check="not_assessed",
                disjointness_verified=False,
            )
            meta["overlap_check"] = "not_assessed"
            meta["disjointness_verified"] = False
    elif load_mode == "replace":
        req_fields = ("intended_dataset", "expected_revision", "observed_dataset", "observed_revision")
        if any(not ic.get(f) for f in req_fields):
            add_issue("replacement_target_unverified", severity="unknown", writes_authorized=False)
            meta["writes_authorized"] = False
        elif (
            ic.get("intended_dataset") != ic.get("observed_dataset")
            or ic.get("expected_revision") != ic.get("observed_revision")
        ):
            add_issue(
                "replacement_target_mismatch",
                row=1,
                intended_dataset=ic.get("intended_dataset"),
                observed_dataset=ic.get("observed_dataset"),
                expected_revision=ic.get("expected_revision"),
                observed_revision=ic.get("observed_revision"),
                writes_authorized=False,
            )
            meta["writes_authorized"] = False

    # Mapping completeness / truncated unmatched queue worklist
    mc = ic.get("mapping_contract") or {}
    if mc.get("source_unmatched_count") is not None and mc.get("displayed_unmatched_count") is not None:
        src_u = int(mc["source_unmatched_count"])
        disp_u = int(mc["displayed_unmatched_count"])
        if src_u > disp_u:
            add_issue(
                "unmatched_worklist_truncated",
                source_unmatched_count=src_u,
                displayed_unmatched_count=disp_u,
                missing_worklist_rows=src_u - disp_u,
                all_rows_disposed=False,
            )
            meta["coverage_status"] = "INCOMPLETE"
    if mc.get("complete_search") is False:
        m_obs = mc.get("matches_observed")
        if m_obs is not None and int(m_obs) > 1:
            add_issue("known_ambiguous_key", matches_observed=int(m_obs), evidence_complete=False)
        elif m_obs == 1:
            add_issue("partial_search_uniqueness_unverified", severity="unknown", uniqueness_verified=False)

    # Ambiguous mapping target cardinality inside mapping_contract.lookup_rows
    for mk, mrows in (mc.get("lookup_matches") or {}).items():
        if len(mrows) > 1:
            add_issue("ambiguous_complete_key", key=mk, match_count=len(mrows), aggregate_or_first_match_selected=False)

    # Check required composite mapping key columns exist
    for mkcol in mc.get("mapping_key_columns") or []:
        if mkcol not in positions or len(positions[mkcol]) != 1:
            add_issue("missing_mapping_column", row=1, column=mkcol)

    return meta


def validate_csv_load(
    csv_text: str,
    columns: list[dict[str, Any]],
    *,
    key_columns: list[str] | None = None,
    mapping: dict[str, str] | None = None,
    mapping_column: str | None = None,
    amount_column: str | None = None,
    max_issues: int = 50,
    intake_contract: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Screen bounded CSV input against schema, exact-text keys, intake contracts, and optional mapping table."""
    if not isinstance(csv_text, str) or not csv_text or "\x00" in csv_text:
        raise ValidationError("Supply non-empty CSV text without NUL bytes.")
    raw_bytes = csv_text.encode("utf-8")
    if len(raw_bytes) > MAX_CSV_BYTES:
        raise ValidationError(f"CSV exceeds {MAX_CSV_BYTES} UTF-8 bytes; no partial pass is returned.")
    if type(max_issues) is not int or not 1 <= max_issues <= 100:
        raise ValidationError("max_issues must be an integer between 1 and 100.")

    schema = _normalize_schema(columns)
    names = [c["name"] for c in schema]
    keys = [] if key_columns is None else list(key_columns)
    if len(keys) > 8 or any(k not in names for k in keys) or len(set(keys)) != len(keys):
        raise ValidationError("key_columns must be at most 8 distinct schema column names.")

    ic = intake_contract or {}
    has_ic = intake_contract is not None

    issues: list[dict[str, Any]] = []
    issue_count = error_count = unknown_count = 0

    def add_issue(
        code: str,
        *,
        row: int | None = None,
        column: str | None = None,
        severity: str = "error",
        **extra: Any,
    ) -> None:
        nonlocal issue_count, error_count, unknown_count
        issue_count += 1
        if severity == "error":
            error_count += 1
        elif severity == "unknown":
            unknown_count += 1
        if len(issues) < max_issues:
            entry: dict[str, Any] = {"code": code, "severity": severity, **extra}
            if row is not None:
                entry["row"] = row
            if column is not None:
                entry["column"] = column
            issues.append(entry)

    reader = csv.reader(io.StringIO(csv_text.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        header = next(reader)
    except (csv.Error, StopIteration) as exc:
        raise ValidationError("CSV structure is invalid or header is missing.") from exc

    if not 1 <= len(header) <= MAX_COLUMNS or any(len(h) > 128 for h in header):
        raise ValidationError("CSV header must contain between 1 and 64 bounded column names.")

    positions: dict[str, list[int]] = {}
    for idx, col_name in enumerate(header):
        positions.setdefault(col_name, []).append(idx)

    for col_name, idxs in positions.items():
        if len(idxs) > 1:
            add_issue("duplicate_header", row=1, column=col_name, occurrences=len(idxs))
        if col_name not in names:
            add_issue("unexpected_column", row=1, column=col_name)
    for col_name in names:
        if col_name not in positions:
            add_issue("missing_column", row=1, column=col_name)

    order_matches = header == names
    if not order_matches and len(header) == len(names) and set(header) == set(names):
        add_issue("column_order_mismatch", row=1)

    for col in schema:
        if col["type"] not in SUPPORTED_TYPES:
            add_issue("unsupported_column_type", column=col["name"], severity="unknown", declared_type=col["type"])

    if mapping is not None:
        mc = ic.get("mapping_contract") or {}
        if not mapping_column and not mc.get("mapping_key_columns"):
            add_issue("missing_mapping_column", row=1, detail="mapping supplied without mapping_column")
        elif mapping_column and (mapping_column not in positions or len(positions[mapping_column]) != 1):
            add_issue("missing_mapping_column", row=1, column=mapping_column)
        if amount_column and (amount_column not in positions or len(positions[amount_column]) != 1):
            add_issue("missing_amount_column", row=1, column=amount_column)

    contract_meta = _apply_header_contracts(ic, schema, positions, add_issue) if has_ic else {}

    # Prepare row-level intake contract controls
    period_col = ic.get("period_column")
    allowed_periods: set[str] = set()
    if ic.get("intended_period") is not None and ic.get("intended_period") != "":
        allowed_periods.add(str(ic["intended_period"]))
    for ap in ic.get("allowed_periods") or []:
        allowed_periods.add(str(ap))

    entity_col = ic.get("entity_column")
    allowed_entities = {str(e) for e in (ic.get("allowed_entities") or [])}

    existing_key_set: set[tuple[str, ...]] = {tuple(str(v) for v in ek) for ek in (ic.get("existing_keys") or [])}
    sign_mult_col = ic.get("sign_multiplier_column")
    wildcard_check = bool(ic.get("wildcard_key_check", False))
    reject_blank_sentinel = bool(ic.get("reject_blank_sentinel", has_ic))
    blank_semantics = ic.get("blank_semantics")
    approval_col = ic.get("approval_column")
    mc = ic.get("mapping_contract") or {}
    mapping_key_cols: list[str] = list(mc.get("mapping_key_columns") or ([] if not mapping_column else [mapping_column]))

    role_col = ic.get("row_role_column")
    additive_roles = set(ic.get("additive_roles") or ["DETAIL", "CURRENT"])
    control_roles = set(ic.get("control_total_roles") or ["CONTROL_TOTAL", "SUBTOTAL"])
    non_input_roles = set(ic.get("non_input_roles") or ["history_only_total", "derived", "HISTORY"])
    consumption_col = ic.get("consumption_flag_column")
    write_flag_col = ic.get("write_requested_column")
    eq_cols: list[str] = list(ic.get("equilibrium_group_columns") or [])
    rf_cols: dict[str, str] = dict(ic.get("rollforward_columns") or {})

    totals = {
        c["name"]: {"total": Decimal(0), "validated_nonempty_values": 0, "invalid_values": 0}
        for c in schema
        if c["type"] in {"integer", "decimal"}
    }
    seen_keys: dict[tuple[str, ...], int] = {}
    row_count = invalid_width_rows = duplicate_key_count = missing_key_count = structural_errors = 0
    unmapped_keys: dict[str, dict[str, Any]] = {}
    mapped_groups: dict[str, Decimal] = {}
    unmapped_amount = Decimal(0)
    detail_total = Decimal(0)
    control_total = Decimal(0)
    control_rows_seen = 0
    eq_sums: dict[tuple[str, ...], Decimal] = {}

    # Track structural errors separately if caller asks for structure_only status
    structural_errors = error_count

    try:
        for row in reader:
            row_count += 1
            src_row = row_count + 1
            if row_count > MAX_ROWS:
                raise ValidationError(f"CSV exceeds {MAX_ROWS} data rows; no partial pass is returned.")
            if any(len(v) > MAX_FIELD_CHARS for v in row):
                raise ValidationError(f"CSV field exceeds {MAX_FIELD_CHARS} characters.")
            if len(row) != len(header):
                invalid_width_rows += 1
                add_issue("row_width_mismatch", row=src_row, expected_columns=len(header), actual_columns=len(row))
                continue

            values = {name: row[idxs[0]] for name, idxs in positions.items() if len(idxs) == 1}
            row_role = values.get(role_col) if role_col else None
            is_control = bool(role_col and row_role in control_roles)
            is_non_input = bool(
                (role_col and row_role in non_input_roles)
                or (consumption_col and str(values.get(consumption_col, "")).strip().lower() in {"false", "no", "0"})
            )
            is_additive = (not is_control) and (not is_non_input) and (not role_col or not additive_roles or row_role in additive_roles)

            for col in schema:
                name, kind = col["name"], col["type"]
                if name not in values:
                    continue
                raw = values[name]
                if raw == "":
                    if blank_semantics == "unapproved" and name == amount_column:
                        add_issue("unapproved_blank_amount", row=src_row, column=name, severity="unknown", implicit_zero=False)
                        continue
                    if col["required"]:
                        add_issue("required_value_missing", row=src_row, column=name)
                        if name in totals:
                            totals[name]["invalid_values"] += 1
                    continue
                ok = _check_value(raw, kind)
                if ok is False:
                    add_issue("invalid_value_type", row=src_row, column=name, expected_type=kind)
                    if name in totals:
                        totals[name]["invalid_values"] += 1
                elif ok and name in totals:
                    parsed_num = _parse_num(raw, kind)
                    with localcontext() as ctx:
                        ctx.prec = 1600
                        # Exclude control_total and non-input rows from additive numeric totals when row_role_column is active
                        if not role_col or is_additive:
                            totals[name]["total"] += parsed_num  # type: ignore[operator]
                    totals[name]["validated_nonempty_values"] += 1

            # Literal "(blank)" sentinel guard
            if reject_blank_sentinel:
                for ck in set(keys + mapping_key_cols):
                    if ck in values and values[ck].strip().lower() == "(blank)":
                        add_issue("literal_blank_sentinel", row=src_row, column=ck, value=values[ck])

            # Wildcard character guard
            if wildcard_check:
                for ck in set(keys + mapping_key_cols):
                    if ck in values and any(ch in values[ck] for ch in "*?~"):
                        add_issue("wildcard_character_in_key", row=src_row, column=ck, value=values[ck])

            # Key uniqueness + append overlap
            if keys:
                if any(k not in values or values[k] == "" for k in keys):
                    missing_key_count += 1
                    add_issue("key_value_missing", row=src_row)
                else:
                    k_tuple = tuple(values[k] for k in keys)
                    if k_tuple in seen_keys:
                        duplicate_key_count += 1
                        add_issue("duplicate_key", row=src_row, first_row=seen_keys[k_tuple])
                    else:
                        seen_keys[k_tuple] = src_row
                    if ic.get("load_mode") == "append" and existing_key_set and k_tuple in existing_key_set:
                        add_issue("existing_key_overlap", row=src_row, key=list(k_tuple), automatic_mode_switch=False)

            # Period & entity scope checks
            if period_col and allowed_periods and period_col in values and values[period_col] != "":
                if values[period_col] not in allowed_periods:
                    add_issue(
                        "period_mismatch",
                        row=src_row,
                        column=period_col,
                        observed=values[period_col],
                        expected=sorted(allowed_periods),
                    )
            if entity_col and allowed_entities and entity_col in values and values[entity_col] != "":
                if values[entity_col] not in allowed_entities:
                    add_issue("unexpected_entity", row=src_row, column=entity_col, value=values[entity_col])

            # Sign multiplier {+1, -1} check
            if sign_mult_col and sign_mult_col in values and (not is_control):
                sm = values[sign_mult_col].strip()
                if sm not in VALID_SIGN_MULTIPLIERS:
                    add_issue("invalid_sign_multiplier", row=src_row, column=sign_mult_col, value=sm)

            # Approval check
            if approval_col and approval_col in values and amount_column and values.get(amount_column, "") != "":
                if values[approval_col].strip() == "":
                    add_issue("missing_amount_approval", row=src_row, column=approval_col, severity="unknown")

            # Non-input row write guard (e.g. history_only_total or consumption_flag=false)
            if is_non_input:
                write_attempted = (
                    (write_flag_col and str(values.get(write_flag_col, "")).strip().lower() in {"true", "yes", "1"})
                    or bool(ic.get("check_non_input_writes"))
                )
                if write_attempted:
                    add_issue(
                        "non_input_row_write_blocked",
                        row=src_row,
                        column=role_col or consumption_col,
                        role=row_role,
                        eligible_for_owner_amount_write=False,
                        preserve_history=True,
                        overwrite_derived_total=False,
                    )

            # Detail vs control totals, per-group equilibrium, and rollforward conservation
            amt_parsed = None
            if amount_column and amount_column in values and values[amount_column] != "":
                amt_parsed = _parse_num(values[amount_column], "decimal")
            if amt_parsed is not None:
                with localcontext() as ctx:
                    ctx.prec = 1600
                    if is_control:
                        control_rows_seen += 1
                        control_total += amt_parsed
                    elif is_additive:
                        detail_total += amt_parsed
                        if eq_cols and all(c in values for c in eq_cols):
                            gt = tuple(values[c] for c in eq_cols)
                            eq_sums[gt] = eq_sums.get(gt, Decimal(0)) + amt_parsed

            if rf_cols and is_additive:
                bcol, ncol, ecol = rf_cols.get("beginning", ""), rf_cols.get("net_change", ""), rf_cols.get("ending", "")
                if bcol in values and ncol in values and ecol in values:
                    bv = _parse_num(values[bcol], "decimal")
                    nv = _parse_num(values[ncol], "decimal")
                    ev = _parse_num(values[ecol], "decimal")
                    if bv is not None and nv is not None and ev is not None:
                        with localcontext() as ctx:
                            ctx.prec = 1600
                            diff = (bv + nv) - ev
                            if diff != 0:
                                add_issue(
                                    "rollforward_conservation_mismatch",
                                    row=src_row,
                                    beginning=format(bv, "f"),
                                    net_change=format(nv, "f"),
                                    ending=format(ev, "f"),
                                    variance=format(diff, "f"),
                                )

            # Mapping checks (supports single mapping_column or composite mapping_key_columns)
            if mapping is not None and mapping_key_cols and all(c in values for c in mapping_key_cols):
                if any(values[c] == "" for c in mapping_key_cols):
                    missing_cols = [c for c in mapping_key_cols if values[c] == ""]
                    add_issue("missing_key_component", row=src_row, severity="unknown", missing_key_fields=missing_cols)
                else:
                    mkey = mapping_key_cols[0] and ("\x1f".join(values[c] for c in mapping_key_cols) if len(mapping_key_cols) > 1 else values[mapping_key_cols[0]])
                    amt = amt_parsed if amt_parsed is not None else Decimal(0)
                    amt_ok = amt_parsed is not None
                    if mkey in mapping:
                        target = mapping[mkey]
                        if is_additive:
                            with localcontext() as ctx:
                                ctx.prec = 1600
                                mapped_groups[target] = mapped_groups.get(target, Decimal(0)) + (amt if amt_ok else Decimal(0))
                    else:
                        entry = unmapped_keys.setdefault(mkey, {"rows": [], "amount": Decimal(0)})
                        entry["rows"].append(src_row)
                        if amt_ok and is_additive:
                            with localcontext() as ctx:
                                ctx.prec = 1600
                                entry["amount"] += amt
                                unmapped_amount += amt
                        add_issue("unmapped_value", row=src_row, column=",".join(mapping_key_cols), value=mkey)
    except csv.Error as exc:
        raise ValidationError(f"Malformed CSV row: {exc}") from exc

    if row_count == 0:
        if ic.get("empty_source_verdict") == "INCOMPLETE":
            add_issue("empty_source_no_data", severity="unknown")
        else:
            add_issue("no_data_rows")

    # Post-scan detail-vs-control residual check
    role_summary = None
    if role_col and control_rows_seen > 0:
        with localcontext() as ctx:
            ctx.prec = 1600
            residual = control_total - detail_total
            abs_res = abs(residual)
        tol_raw = ic.get("approved_residual_tolerance")
        tol_ref = ic.get("tolerance_approval_ref")
        tol_val = _parse_num(str(tol_raw), "decimal") if tol_raw is not None else None
        approved = residual == 0 or (tol_val is not None and abs_res <= tol_val and bool(tol_ref))
        if not approved:
            add_issue(
                "detail_control_residual_unapproved",
                detail_total=format(detail_total, "f"),
                control_total=format(control_total, "f"),
                residual=format(residual, "f"),
                unapproved_residual_plug_rejected=True,
            )
        role_summary = {
            "detail_total": format(detail_total, "f"),
            "control_total": format(control_total, "f"),
            "residual": format(residual, "f"),
            "control_rows_excluded_from_detail_sum": True,
            "residual_approved": approved,
        }

    # Post-scan per-group equilibrium check
    if eq_cols and eq_sums:
        imbalanced = [
            {"group": list(gt), "balance": format(val, "f")}
            for gt, val in sorted(eq_sums.items())
            if val != 0
        ]
        if imbalanced:
            add_issue("group_equilibrium_imbalance", groups=imbalanced[:10], count=len(imbalanced))

    numeric_totals = {
        name: {
            "total": format(val["total"], "f"),
            "validated_nonempty_values": val["validated_nonempty_values"],
            "invalid_values": val["invalid_values"],
            "source_units": "unscaled",
            "complete": val["invalid_values"] == 0 and invalid_width_rows == 0 and len(positions.get(name, [])) == 1,
        }
        for name, val in totals.items()
    }

    verdict = "HOLD" if error_count else ("INCOMPLETE" if unknown_count else "READY")
    result: dict[str, Any] = {
        "verdict": verdict,
        "valid_local_screen": verdict == "READY",
        "native_import_verified": False,
        "csv_bytes": len(raw_bytes),
        "row_count": row_count,
        "header_matches_schema_order": order_matches,
        "key_columns": keys,
        "duplicate_key_count": duplicate_key_count,
        "missing_key_count": missing_key_count,
        "issue_count": issue_count,
        "issues": issues,
        "issues_truncated": issue_count > len(issues),
        "numeric_totals": numeric_totals,
    }
    if role_summary is not None:
        result["role_summary"] = role_summary
    if has_ic:
        result["intake_contract_summary"] = {
            **contract_meta,
            "structure_status": "PASS" if (structural_errors == 0 and invalid_width_rows == 0) else "HOLD",
            "period_check": contract_meta.get("period_check", "HOLD" if any(i["code"] == "period_mismatch" for i in issues) else ("PASS" if period_col and allowed_periods else "not_assessed")),
        }
    if mapping is not None and mapping_key_cols:
        result["mapping_summary"] = {
            "mapping_column": mapping_column or "+".join(mapping_key_cols),
            "mapped_targets": {k: format(v, "f") for k, v in sorted(mapped_groups.items())},
            "unmapped_key_count": len(unmapped_keys),
            "unmapped_residual_amount": format(unmapped_amount, "f"),
            "unmapped_keys": {
                k: {"row_count": len(v["rows"]), "sample_rows": v["rows"][:10], "amount": format(v["amount"], "f")}
                for k, v in sorted(unmapped_keys.items())
            },
        }
    return result
