#!/usr/bin/env python3

"""
NEXFTS YAML Validator
====================

Validates a NEXFTS YAML file against a JSON Schema (Draft 2020-12).

- No deprecated RefResolver
- No referencing.Registry needed (single-schema use case)
- VS-Code-friendly error output with line/column numbers
"""

import argparse
import json
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from ruamel.yaml import YAML

# ---------------------------------------------------------------------------
# YAML loader with line/column tracking
# ---------------------------------------------------------------------------
yaml_rt = YAML(typ="rt")


def load_yaml_with_positions(path: Path):
    with path.open("r", encoding="utf-8") as f:
        return yaml_rt.load(f)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Helper: format jsonschema error path
# ---------------------------------------------------------------------------
def format_path(error_path, yaml_obj=None):
    """
    Convert ['steps', 4, 'duration', 'unit']
    -> steps[id=17].duration.unit

    When yaml_obj is provided and the path starts with 'steps'/<int>,
    the array index is replaced with the step's 'id' value for clarity.
    """
    path = list(error_path)
    parts = []
    for i, p in enumerate(path):
        if isinstance(p, int):
            # Try to resolve the step id from yaml_obj
            step_id_label = str(p)  # fallback: raw index
            if yaml_obj is not None and i >= 1 and path[i - 1] == "steps":
                try:
                    step_id_label = f"id={yaml_obj['steps'][p]['id']}"
                except Exception:
                    pass
            parts[-1] = f"{parts[-1]}[{step_id_label}]"
        else:
            parts.append(str(p))
    return ".".join(parts) if parts else "(root)"


# ---------------------------------------------------------------------------
# Helper: resolve YAML node and location
# ---------------------------------------------------------------------------
def resolve_yaml_node(yaml_obj, error_path):
    try:
        node = yaml_obj
        for p in error_path:
            node = node[p]
        return node
    except Exception:
        return None


def get_line_col(node):
    """Return 1-based (line, col) for a ruamel YAML node.

    For CommentedMap / CommentedSeq the position is stored in node.lc.
    Falls back to (None, None) if no position is available.
    """
    if node is None:
        return None, None
    lc = getattr(node, "lc", None)
    if lc is not None:
        return lc.line + 1, lc.col + 1
    return None, None


def get_step_node(yaml_obj, error_path):
    """Return the YAML node for the enclosing step (steps[n]),
    so we can fall back to the step's start line when the
    erroneous sub-node itself has no position info."""
    path = list(error_path)
    try:
        if len(path) >= 2 and path[0] == "steps" and isinstance(path[1], int):
            return yaml_obj["steps"][path[1]]
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Helper: build a human-readable hint about the offending element
# ---------------------------------------------------------------------------
def format_hint(err, parent_node):
    """Return a short hint string that identifies the offending element,
    or None if no useful hint can be produced.

    Strategy per validator type:
    - required  : the required key is missing; look for similar keys in the
                  parent node that might be typos (e.g. "umit" instead of "unit")
    - enum      : show the actual (invalid) value and the allowed choices
    - type      : show the actual (wrong-type) value
    - anyOf/oneOf/allOf: skip – the instance would be the whole object
    """
    import re

    validator = err.validator

    if validator == "required":
        # err.instance is the object that is missing the required key
        # err.validator_value is the list of required keys for this rule
        # err.message names the specific missing key
        m = re.match(r"'(.+?)' is a required property", err.message)
        missing_key = m.group(1) if m else None

        if missing_key is not None:
            # Use err.instance (the actual object being validated) – it has all
            # present keys including any typo'd ones
            instance = err.instance
            if hasattr(instance, "keys"):
                present_keys = set(instance.keys())
                required_keys = set(err.validator_value)
                # Well-known optional keys that are valid and should not be flagged
                known_optional = {
                    "medium",
                    "description",
                    "comment",
                    "logic",
                    "goto",
                    "at",
                    "name",
                    "operator",
                    "target_id",
                    "level",
                    "count",
                    "result",
                }
                # Keys that are present, not required and not a known optional key
                unexpected = present_keys - required_keys - known_optional
                if unexpected:
                    return (
                        f"missing key '{missing_key}' – "
                        f"found unexpected key(s): {', '.join(repr(k) for k in sorted(unexpected))} "
                        f"(typo?)"
                    )
            return f"missing key '{missing_key}'"

    elif validator == "enum":
        actual = err.instance
        allowed = err.validator_value
        return f"invalid value {actual!r} – allowed: {allowed}"

    elif validator == "type":
        actual = err.instance
        expected_type = err.validator_value
        return f"expected type '{expected_type}', got {type(actual).__name__} {actual!r}"

    elif validator in ("anyOf", "oneOf", "allOf"):
        return None  # instance is a whole object, not useful to print

    else:
        # For other validators (pattern, minimum, …) show the instance if it is scalar
        actual = err.instance
        if isinstance(actual, (str, int, float, bool)):
            return f"offending value: {actual!r}"

    return None


# ---------------------------------------------------------------------------
# Validation logic
# ---------------------------------------------------------------------------
def validate(schema: dict, yaml_obj):
    validator = Draft202012Validator(schema)
    return sorted(validator.iter_errors(yaml_obj), key=lambda e: list(e.path))


# ---------------------------------------------------------------------------
# Semantic checks (not expressible in JSON Schema)
# ---------------------------------------------------------------------------

# Units that belong to the same physical dimension.
# Used to distinguish "same family, different scale" from "wrong dimension".
_UNIT_FAMILIES = [
    {"A", "mA"},
    {"V", "mV"},
    {"Ah"},
    {"degC"},
    {"s", "seconds", "min", "minutes", "h", "hours"},
]


def _unit_family(unit: str) -> frozenset | None:
    for family in _UNIT_FAMILIES:
        if unit in family:
            return frozenset(family)
    return None


def _extract_identifiers(expr: str) -> set:
    """Return all identifier tokens in an expression string, e.g. 'Icc' from '0.6 * Icc'."""
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expr))


class SemanticError:
    """Lightweight stand-in for a jsonschema ValidationError for semantic issues."""

    def __init__(self, path: list, message: str, hint: str | None = None):
        self.path = path  # list of keys / indices (same convention as jsonschema)
        self.message = message
        self.hint = hint
        self.validator = "semantic"
        self.validator_value = None


def check_unit_consistency(yaml_obj) -> list:
    """
    Semantic rule: when a step field's ``value`` is a string expression that
    references a ``global_values`` key, the ``unit`` in the step field must
    exactly match the ``unit`` declared for that key in ``global_values``.

    Three cases:
    - Exact match               → OK
    - Same dimension, different scale (e.g. A vs mA) → error (scale ambiguity)
    - Different dimension       → error (dimensional mismatch)

    Checked fields: ``current``, ``voltage`` (the two fields that can carry
    global_values expressions in operational steps).
    """
    errors = []
    global_values = yaml_obj.get("global_values") or {}
    steps = yaml_obj.get("steps") or []

    checkable_fields = ["current", "voltage", "duration"]

    for step_idx, step in enumerate(steps):
        step_id = step.get("id", step_idx)

        for field_name in checkable_fields:
            field = step.get(field_name)
            if field is None:
                continue

            value = field.get("value")
            step_unit = field.get("unit")

            # Only relevant when value is a string expression and unit is present
            if not isinstance(value, str) or step_unit is None:
                continue

            for ident in _extract_identifiers(value):
                if ident not in global_values:
                    continue

                gv_unit = global_values[ident].get("unit")
                if gv_unit is None or gv_unit == step_unit:
                    continue  # no unit defined for key, or units match – OK

                path = ["steps", step_idx, field_name, "unit"]

                step_family = _unit_family(step_unit)
                gv_family = _unit_family(gv_unit)

                if step_family is not None and step_family == gv_family:
                    # Same physical dimension but different scale factor
                    hint = (
                        f"'{ident}' is defined as {gv_unit} in global_values – "
                        f"step unit '{step_unit}' is in the same dimension but at a "
                        f"different scale; the numeric value of '{ident}' ({global_values[ident].get('value')}) "
                        f"would be misinterpreted (e.g. {global_values[ident].get('value')} {gv_unit} ≠ "
                        f"{global_values[ident].get('value')} {step_unit})"
                    )
                else:
                    # Different physical dimensions – definite error
                    hint = (
                        f"'{ident}' is defined as {gv_unit} in global_values – "
                        f"step unit '{step_unit}' has a different physical dimension"
                    )

                errors.append(
                    SemanticError(
                        path=path,
                        message=(
                            f"unit mismatch: steps[id={step_id}].{field_name}.unit is '{step_unit}' "
                            f"but '{ident}' in global_values has unit '{gv_unit}'"
                        ),
                        hint=hint,
                    )
                )

    return errors


def check_cumulative_charge(yaml_obj) -> list:
    """
    Semantic rules for ``limit.cumulative_charge`` blocks:

    1. ``steps`` must contain the id of the current step (otherwise the step
       would not contribute to its own limit – almost certainly a mistake).
    2. All step ids listed in ``steps`` must exist in the sequence.
    3. Non-current steps must appear *before* the current step in the sequence
       (you cannot reference a future step's charge).
    """
    errors = []
    steps_list = yaml_obj.get("steps") or []
    step_ids = {s.get("id") for s in steps_list if s.get("id") is not None}
    id_to_index = {s.get("id"): i for i, s in enumerate(steps_list) if s.get("id") is not None}

    for step_idx, step in enumerate(steps_list):
        step_id = step.get("id")
        cum = (step.get("limit") or {}).get("cumulative_charge")
        if cum is None:
            continue

        ref_steps = cum.get("steps") or []
        path_base = ["steps", step_idx, "limit", "cumulative_charge", "steps"]

        # Rule 1: current step id must be in the list
        if step_id is not None and step_id not in ref_steps:
            errors.append(
                SemanticError(
                    path=path_base,
                    message=(
                        f"steps[id={step_id}].limit.cumulative_charge.steps does not include "
                        f"the current step id ({step_id}) – the current step must be listed "
                        f"so its own charge is counted"
                    ),
                    hint=f"add {step_id} to the steps list, e.g. steps: {sorted(ref_steps + [step_id])}",
                )
            )

        # Rule 2 + 3: all referenced step ids must exist and not be future steps
        for ref_id in ref_steps:
            if ref_id not in step_ids:
                errors.append(
                    SemanticError(
                        path=path_base,
                        message=(
                            f"steps[id={step_id}].limit.cumulative_charge.steps references "
                            f"step id {ref_id} which does not exist in the sequence"
                        ),
                        hint="check that all step ids in the steps list are defined in the sequence",
                    )
                )
            elif ref_id != step_id and id_to_index.get(ref_id, -1) > step_idx:
                errors.append(
                    SemanticError(
                        path=path_base,
                        message=(
                            f"steps[id={step_id}].limit.cumulative_charge.steps references "
                            f"future step id {ref_id} – only completed (earlier) steps can be referenced"
                        ),
                        hint="cumulative_charge can only sum charge from steps that appear earlier in the sequence",
                    )
                )

    return errors


def check_step_ids(yaml_obj) -> list:
    """
    Semantic rules for step ``id`` fields:

    1. No duplicate IDs – every step must have a unique id.
    2. IDs must be consecutive starting at 1 (1, 2, 3, …) with no gaps.

    Both rules catch renumbering mistakes that JSON Schema cannot express
    because it validates each item independently without cross-referencing.
    """
    errors = []
    steps = yaml_obj.get("steps") or []

    seen_ids: dict[int, int] = {}  # id value -> first array index
    id_list: list[int] = []

    for step_idx, step in enumerate(steps):
        step_id = step.get("id")
        if step_id is None:
            continue  # missing id is already caught by JSON Schema

        if step_id in seen_ids:
            first_idx = seen_ids[step_id]
            errors.append(
                SemanticError(
                    path=["steps", step_idx, "id"],
                    message=(
                        f"duplicate step id {step_id}: "
                        f"first occurrence at steps[{first_idx}], "
                        f"repeated at steps[{step_idx}]"
                    ),
                    hint="each step must have a unique id; check for renumbering mistakes",
                )
            )
        else:
            seen_ids[step_id] = step_idx
            id_list.append(step_id)

    # Check for gaps / wrong start (only when no duplicates to avoid noisy output)
    if not errors and id_list:
        expected = list(range(1, len(id_list) + 1))
        if id_list != expected:
            errors.append(
                SemanticError(
                    path=["steps"],
                    message=(f"step ids are not consecutive starting at 1: found {id_list}, expected {expected}"),
                    hint="step ids must be 1, 2, 3, … without gaps or wrong start value",
                )
            )

    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="nexfts-validate",
        description="Validate a NEXFTS YAML file against a JSON Schema (Draft 2020-12).",
        epilog=(
            "Examples:\n"
            "  nexfts-validate --schema schema/nexfts.schema.json spec.yaml\n"
            "  nexfts-validate -s schema.json -y coldcrank.yaml\n"
            "  nexfts-validate -s schema.json -y spec.yaml --quiet\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument("-s", "--schema", required=True, type=Path, help="Path to JSON Schema file")

    parser.add_argument("-y", "--yaml", required=True, type=Path, help="Path to NEXFTS YAML file")

    parser.add_argument("-q", "--quiet", action="store_true", help="Only print OK / FAIL (no detailed error list)")

    parser.add_argument("--json", action="store_true", help="Output errors as JSON (for CI / tooling)")

    args = parser.parse_args(argv)

    # --- Load inputs
    try:
        schema = load_json(args.schema)
        yaml_obj = load_yaml_with_positions(args.yaml)
    except FileNotFoundError as e:
        print(f"[ERROR] File not found: {e.filename}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"[ERROR] Could not load input files: {e}", file=sys.stderr)
        return 2

    # --- Validate schema
    try:
        errors = validate(schema, yaml_obj)
    except SchemaError as e:
        print(f"[ERROR] Invalid schema: {e.message}", file=sys.stderr)
        return 2

    # --- Semantic checks (unit consistency, step id uniqueness, cumulative_charge, …)
    semantic_errors = check_unit_consistency(yaml_obj) + check_step_ids(yaml_obj) + check_cumulative_charge(yaml_obj)

    all_errors = errors + semantic_errors

    # --- OK
    if not all_errors:
        print(f"[OK] {args.yaml} is valid against {args.schema}")
        return 0

    # --- FAIL
    if args.json:
        out = []
        for err in all_errors:
            node = resolve_yaml_node(yaml_obj, err.path)
            line, col = get_line_col(node)
            if line is None:
                step_node = get_step_node(yaml_obj, err.path)
                line, col = get_line_col(step_node)
            hint = (
                err.hint
                if isinstance(err, SemanticError)
                else format_hint(err, resolve_yaml_node(yaml_obj, list(err.path)[:-1]) if err.path else None)
            )
            entry = {
                "file": str(args.yaml),
                "path": format_path(err.path, yaml_obj),
                "line": line,
                "column": col,
                "message": err.message,
                "rule": err.validator,
            }
            if hint:
                entry["hint"] = hint
            out.append(entry)
        print(json.dumps(out, indent=2))
        return 1

    print(f"[FAIL] {args.yaml} violates schema {args.schema}")

    if not args.quiet:
        for i, err in enumerate(all_errors, start=1):
            path_str = format_path(err.path, yaml_obj)
            node = resolve_yaml_node(yaml_obj, err.path)
            line, col = get_line_col(node)

            if line is None:
                step_node = get_step_node(yaml_obj, err.path)
                line, col = get_line_col(step_node)

            hint = (
                err.hint
                if isinstance(err, SemanticError)
                else format_hint(err, resolve_yaml_node(yaml_obj, list(err.path)[:-1]) if err.path else None)
            )

            loc = f"{args.yaml}:{line}:{col}" if line is not None else f"{args.yaml}:(unknown location)"

            print(f"\n{i:02d}. {loc}")
            print(f"    Path:    {path_str}")
            print(f"    Error:   {err.message}")
            if hint:
                print(f"    Hint:    {hint}")
            if err.validator_value is not None:
                print(f"    Rule:    {err.validator} = {err.validator_value!r}")
            else:
                print(f"    Rule:    {err.validator}")

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
