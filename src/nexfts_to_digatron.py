#!/usr/bin/env python3
"""
nexfts_to_digatron.py
=====================
Converts a NEXFTS YAML test sequence to Digatron format.

Output (-o):
  Always writes TWO files derived from the given path:
    <stem>.md   – Markdown table (human-readable documentation)
    <stem>.txt  – Digatron skill file (tab-delimited, directly importable)
  The extension of the -o path is ignored; both files are always created.
  Omit -o to print the Markdown to stdout (dry-run, no files written).

Operator language (--language):
  DE  (default): LAD / ELA / ZYK / PAU / INT / BEG / GOTO / SET
  EN           : CHA / DCH / CYC / PAU / INT / BEG / GOTO / SET

Clipboard format (12-column, from live Digatron system analysis):
  Col 0  – '' (always empty)
  Col 1  – Step number
  Col 2  – Label / '!' for comment rows
  Col 3  – Operator keyword (or comment text for '!' rows)
  Col 4  – Sollwert  (nominal value; multi-line with literal \\r\\n)
  Col 5  – Limit     (duration and/or cutoff conditions, \\r\\n-joined)
  Col 6  – Aktion    (GOTO target or action; empty most of the time)
  Col 7  – Registrierung  (recording interval; empty if not specified)
  Col 8  – '' (always empty in observed snapshots)
  Col 9  – DB_ID_1  (set to 0 for new steps; Digatron assigns IDs on paste)
  Col 10 – DB_ID_2  (set to 0)
  Col 11 – DB_ID_3  (set to 0)

Translation rules (digatron-table.md rev. 2026-03-27 +
DESIGN_digatron_table_consistency.md + DESIGN_digatron_gap_analysis.md):

  rest       PAU  : duration → Limit
  discharge  ELA  : current → Sollwert
                    duration + limit.voltage/current → Limit (OR: separate rows;
                    AND: joined with " & ")
                    limit.goto → Aktion ("GOTO <label>")
  charge     LAD  : voltage → Sollwert line 1 (upper voltage for IU characteristic)
                    current → Sollwert line 2 (mandatory; voltage-only not allowed!)
                    duration + limit conditions → Limit
                    limit.goto → Aktion
  begin      BEG  : comment (cycle name) → Sollwert (optional but recommended)
  cycle      ZYK  : count * → Sollwert  (e.g. "30 *")
  goto       GOTO : label(target_id) → Sollwert
                    target step gets label in Label column
  set        SET  : SetT = <value> → Sollwert
                     wait:true  → temperature limit in Limit (e.g. "> 24,5 C")
                     wait:false → no Limit entry
  pause      INT  : comment → Sollwert (operator interrupt; wait for manual continue)
  sub              : procedure name → Operator column (replaces keyword)

Skill-file format (matches SSoF_BEV_precon_#827_v20.txt / coldcrank_EN_digatron.txt):
  Tab-delimited, 11 columns:
    [empty] [Step] [Label] [Operator] [Sollwert] [Limit] [Aktion] [Reg] [0] [0] [0]
  Multi-value cells (multiple Sollwert or Limit lines for one step) are encoded as
  literal backslash-r-backslash-n (r"\\r\\n") within the same cell.

Time units: seconds → "sec", minutes → "min", hours → "h"
Decimal separator: "," (DE) or "." (EN), controlled by --language.

Usage (EXE):
  # dry-run: Markdown to stdout
  nexfts-to-digatron -y input.yaml

  # generate .md and .txt output files
  nexfts-to-digatron -y input.yaml -o output_base

  # same, with EN operators
  nexfts-to-digatron -y input.yaml -o output_base -l EN

  # copy skill file directly to Windows clipboard
  nexfts-to-digatron -y input.yaml -c

Exit codes:
    0  conversion successful
    2  file not found or YAML parse error
"""

import argparse
import re
import sys
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# Operator mappings  (NEXFTS type → Digatron operator)
# ---------------------------------------------------------------------------

OP_DE: dict[str, str] = {
    "charge": "LAD",
    "discharge": "ELA",
    "rest": "PAU",
    "pause": "INT",
    "begin": "BEG",
    "cycle": "ZYK",
    "goto": "GOTO",
    "set": "SET",
}

OP_EN: dict[str, str] = {
    "charge": "CHA",
    "discharge": "DCH",
    "rest": "PAU",
    "pause": "INT",
    "begin": "BEG",
    "cycle": "CYC",
    "goto": "GOTO",
    "set": "SET",
}

# Comparison operators
CMP: dict[str, str] = {
    "less_than": "<",
    "greater_than": ">",
    "equal_to": "=",
    "less_than_or_equal": "<=",
    "greater_than_or_equal": ">=",
}

# Time units: Digatron uses "sec" (not "s")
TIME_UNITS: dict[str, str] = {
    "s": "sec",
    "seconds": "sec",
    "min": "min",
    "minutes": "min",
    "h": "h",
    "hours": "h",
}

# Electrical / other units
OTHER_UNITS: dict[str, str] = {
    "V": "V",
    "mV": "mV",
    "A": "A",
    "mA": "mA",
    "Ah": "Ah",
    "mAh": "mAh",
    "degC": "C",  # Digatron uses "C" for temperature limits
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def norm_unit(u: str) -> str:
    """Normalise a NEXFTS unit to its Digatron equivalent."""
    return TIME_UNITS.get(u) or OTHER_UNITS.get(u, u)


def fmt_num(v: float, lang: str) -> str:
    """Format a number with locale-appropriate decimal separator.

    Integer-valued numbers are shown without a decimal point (10, 680, 25).
    Fractional numbers use the :g format with trailing zeros removed (9.5, 14.4).
    """
    if v == int(v):
        return str(int(v))
    text = f"{v:g}"
    return text.replace(".", ",") if lang == "DE" else text


def build_globals(gv_raw: dict) -> dict:
    """Flatten global_values to {name: numeric_value} dict for eval().

    Supports string expressions that reference other global_values keys
    (e.g. tDCH: "(0.02 * Cn - 0.083) / 48 * 3600").  Resolves iteratively
    until all values are numeric or no further progress can be made.
    """
    resolved: dict = {}
    pending: dict = {}

    for name, entry in gv_raw.items():
        val = entry["value"]
        if isinstance(val, (int, float)):
            resolved[name] = val
        else:
            pending[name] = str(val)

    # Iteratively resolve pending expressions
    changed = True
    while changed and pending:
        changed = False
        still_pending = {}
        for name, expr in pending.items():
            try:
                resolved[name] = float(eval(expr, {"__builtins__": {}}, resolved))  # noqa: S307
                changed = True
            except Exception:
                still_pending[name] = expr
        pending = still_pending

    if pending:
        raise ValueError(
            f"Cannot resolve global_values expressions: {', '.join(f'{k}={v!r}' for k, v in pending.items())}"
        )

    return resolved


def eval_val(raw, gv: dict) -> float:
    """Resolve a NEXFTS value field (number or expression like '0.6 * Icc')."""
    if isinstance(raw, (int, float)):
        return float(raw)
    expr = str(raw)
    if not re.fullmatch(r"[\d\s.+\-*/()A-Za-z_]+", expr):
        raise ValueError(f"Unsafe expression: {expr!r}")
    try:
        return float(eval(expr, {"__builtins__": {}}, gv))  # noqa: S307
    except Exception as exc:
        raise ValueError(f"Cannot evaluate {expr!r}: {exc}") from exc


def fvu(raw, unit: str, gv: dict, lang: str) -> str:
    """Evaluate an expression and return a formatted 'value unit' string."""
    return f"{fmt_num(eval_val(raw, gv), lang)} {norm_unit(unit)}"


def fmt_cond(cond: dict, gv: dict, lang: str) -> str:
    """Format a limit condition dict as e.g. '< 9,5 V'."""
    op = CMP.get(cond.get("operator", ""), "?")
    val = eval_val(cond["value"], gv)
    u = norm_unit(cond["unit"])
    return f"{op} {fmt_num(val, lang)} {u}"


# ---------------------------------------------------------------------------
# Label pre-pass
# ---------------------------------------------------------------------------


def collect_targets(steps: list) -> set:
    """Return the set of step IDs that are GOTO targets (need a Label entry)."""
    out: set[int] = set()
    for s in steps:
        if s.get("type") == "goto":
            out.add(s["target_id"])
        lim = s.get("limit") or {}
        if isinstance(lim, dict) and "goto" in lim:
            out.add(lim["goto"]["target_id"])
    return out


def make_label(step_id: int) -> str:
    """Generate a Digatron label name for a step ID."""
    return f"s{step_id}"


# ---------------------------------------------------------------------------
# Row builder
# ---------------------------------------------------------------------------

_EMPTY: dict = {
    "schritt": "",
    "label": "",
    "operator": "",
    "sollwert": "",
    "limit": "",
    "aktion": "",
    "registrierung": "",
}


def _cont(**kw) -> dict:
    """Return a continuation row (no step number) with the given field values."""
    r = dict(_EMPTY)
    r.update(kw)
    return r


def build_rows(step: dict, gv: dict, lang: str, op_map: dict, targets: set) -> list[dict]:
    """Return a list of table row dicts for one NEXFTS step.

    The first row carries schritt/label/operator; continuation rows (for multi-line
    Sollwert or Limit cells) have empty schritt/label/operator.
    """
    stype = step["type"]
    sid = step["id"]

    # sub: procedure name goes directly in the Operator column
    if stype == "sub":
        op = step.get("name", "SUB")
    else:
        op = op_map.get(stype, stype.upper())

    label = make_label(sid) if sid in targets else ""

    base: dict = {
        "schritt": str(sid),
        "label": label,
        "operator": op,
        "sollwert": "",
        "limit": "",
        "aktion": "",
        "registrierung": "",
    }

    rows: list[dict] = []

    # -------------------------------------------------------------------------
    # PAU – rest
    # -------------------------------------------------------------------------
    if stype == "rest":
        lim = step.get("limit") or {}

        # conditional GOTO → Aktion column
        if "goto" in lim:
            base["aktion"] = f"GOTO {make_label(lim['goto']['target_id'])}"

        # duration is always the primary limit
        lparts: list[str] = [fvu(step["duration"]["value"], step["duration"]["unit"], gv, lang)]

        # additional voltage/current limit conditions
        for key in ("voltage", "current"):
            if key in lim:
                lparts.append(fmt_cond(lim[key], gv, lang))

        logic = lim.get("logic", "OR") if lim else "OR"
        if logic == "AND":
            base["limit"] = " & ".join(lparts)
        else:
            base["limit"] = lparts[0]
        rows.append(base)
        for lp in lparts[1:]:
            if logic != "AND":
                rows.append(_cont(limit=lp))

    # -------------------------------------------------------------------------
    # ELA / DCH – discharge
    # -------------------------------------------------------------------------
    elif stype == "discharge":
        base["sollwert"] = fvu(step["current"]["value"], step["current"]["unit"], gv, lang)

        lim = step.get("limit") or {}
        logic = lim.get("logic", "OR") if lim else "OR"

        # conditional GOTO → Aktion column
        if "goto" in lim:
            base["aktion"] = f"GOTO {make_label(lim['goto']['target_id'])}"

        # build ordered list of limit parts: duration first, then voltage/current
        lparts: list[str] = []
        if "duration" in step:
            lparts.append(fvu(step["duration"]["value"], step["duration"]["unit"], gv, lang))
        for key in ("voltage", "current"):
            if key in lim:
                lparts.append(fmt_cond(lim[key], gv, lang))

        if logic == "AND":
            # AND: join all conditions with " & " in a single Limit cell
            base["limit"] = " & ".join(lparts)
            rows.append(base)
        else:
            # OR (default): first part in base row, further parts as continuation rows
            if lparts:
                base["limit"] = lparts[0]
            rows.append(base)
            for lp in lparts[1:]:
                rows.append(_cont(limit=lp))

    # -------------------------------------------------------------------------
    # LAD / CHA – charge
    # -------------------------------------------------------------------------
    elif stype == "charge":
        lim = step.get("limit") or {}

        # duration → Limit of base row
        if "duration" in step:
            base["limit"] = fvu(step["duration"]["value"], step["duration"]["unit"], gv, lang)

        # conditional GOTO → Aktion column
        if "goto" in lim:
            base["aktion"] = f"GOTO {make_label(lim['goto']['target_id'])}"

        # voltage → Sollwert line 1 (upper voltage for IU characteristic)
        if "voltage" in step:
            base["sollwert"] = fvu(step["voltage"]["value"], step["voltage"]["unit"], gv, lang)
        rows.append(base)

        # current → Sollwert line 2 (MANDATORY – Digatron forbids voltage-only setpoint)
        if "current" in step:
            rows.append(_cont(sollwert=fvu(step["current"]["value"], step["current"]["unit"], gv, lang)))

        # additional limit conditions (voltage / current)
        for key in ("voltage", "current"):
            if key in lim:
                rows.append(_cont(limit=fmt_cond(lim[key], gv, lang)))

    # -------------------------------------------------------------------------
    # BEG – begin (cycle start)
    # -------------------------------------------------------------------------
    elif stype == "begin":
        # optional cycle name from comment (required by schema for begin steps)
        cmt = step.get("comment", "")
        if cmt:
            base["sollwert"] = cmt.split("\n")[0].strip()
        rows.append(base)

    # -------------------------------------------------------------------------
    # ZYK / CYC – cycle (cycle end)
    # -------------------------------------------------------------------------
    elif stype == "cycle":
        # count goes in Sollwert with mandatory "*" suffix (BM_Handbuch p. 198)
        base["sollwert"] = f"{step.get('count', '')} *"
        rows.append(base)

    # -------------------------------------------------------------------------
    # GOTO – unconditional jump
    # -------------------------------------------------------------------------
    elif stype == "goto":
        # target label goes in Sollwert; target step gets its label in Label column
        base["sollwert"] = make_label(step["target_id"])
        rows.append(base)

    # -------------------------------------------------------------------------
    # SET – set temperature (site-specific; requires TASK-based parallel program)
    # -------------------------------------------------------------------------
    elif stype == "set":
        temp = step.get("temperature") or {}
        tv = float(temp.get("value", 0))
        base["sollwert"] = f"SetT = {fmt_num(tv, lang)}"
        if step.get("wait", False):
            # wait until temperature is reached: limit = "> (target - 0.5) C"
            base["limit"] = f"> {fmt_num(tv - 0.5, lang)} C"
        rows.append(base)

    # -------------------------------------------------------------------------
    # SUB – procedure call (procedure name is already in operator field)
    # -------------------------------------------------------------------------
    elif stype == "sub":
        rows.append(base)

    # -------------------------------------------------------------------------
    # INT – pause (operator interrupt; wait for manual continue)
    # -------------------------------------------------------------------------
    elif stype == "pause":
        cmt = step.get("comment", "")
        if cmt:
            base["sollwert"] = cmt.split("\n")[0].strip()
        rows.append(base)

    else:
        rows.append(base)

    return rows


# ---------------------------------------------------------------------------
# Markdown table renderer
# ---------------------------------------------------------------------------

# Internal row keys (language-independent)
MD_KEYS = ["schritt", "label", "operator", "sollwert", "limit", "aktion", "registrierung"]

# Digatron column headers – follow the operator-language switch
MD_HDR_DE = ["Schritt", "Label", "Operator", "Sollwert", "Limit", "Aktion", "Registrierung"]
MD_HDR_EN = ["Step", "Label", "Operator", "Nominal Value", "Limit", "Action", "Registration"]


def render_md_table(rows: list[dict], lang: str) -> str:
    """Render a list of row dicts as a padded Markdown table."""
    hdr = MD_HDR_DE if lang == "DE" else MD_HDR_EN
    ws = [len(h) for h in hdr]
    for row in rows:
        for i, key in enumerate(MD_KEYS):
            ws[i] = max(ws[i], len(row.get(key, "")))

    def fr(cells: list[str]) -> str:
        return "| " + " | ".join(c.ljust(ws[i]) for i, c in enumerate(cells)) + " |"

    out = [fr(hdr), "|" + "|".join("-" * (w + 2) for w in ws) + "|"]
    for row in rows:
        out.append(fr([row.get(k, "") for k in MD_KEYS]))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Digatron skill-file renderer (.txt, tab-delimited)
# ---------------------------------------------------------------------------


def render_skill_file(nexfts: dict, rows: list[dict]) -> str:
    r"""Generate a Digatron-importable skill file (tab-delimited .txt).

    Format matches SSoF_BEV_precon_#827_v20.txt and coldcrank_EN_digatron.txt:
      Header:  \t\t!\t<title>\t\t\t\t\t0\t0\t0
      Steps:   \t<step>\t<label>\t<op>\t<sv>\t<lim>\t<akt>\t<reg>\t0\t0\t0
      Trailer: \t\t\t\t\t\t\t\t\t\t   (empty row)

    Multi-value cells (continuation rows from build_rows) are merged into the
    parent row using a literal "\r\n" separator within the cell string.
    """
    meta = nexfts.get("metadata") or {}
    title = meta.get("description", meta.get("name", "NEXFTS"))
    title = title.split("\n")[0].strip().rstrip(".")

    T = "\t"

    # Merge continuation rows (empty schritt) into the previous step row
    merged: list[dict] = []
    for row in rows:
        if row["schritt"]:  # new step → start fresh
            merged.append(dict(row))
        else:  # continuation → append to last
            last = merged[-1]
            for k in ("sollwert", "limit", "aktion", "registrierung"):
                if row.get(k):
                    sep = r"\r\n"
                    last[k] = (last[k] + sep + row[k]) if last[k] else row[k]

    lines: list[str] = []

    # Header row
    lines.append(f"{T}{T}!{T}{title}{T}{T}{T}{T}{T}0{T}0{T}0")

    # Step rows
    for r in merged:
        lines.append(
            f"{T}{r['schritt']}{T}{r['label']}{T}{r['operator']}"
            f"{T}{r['sollwert']}{T}{r['limit']}{T}{r['aktion']}"
            f"{T}{r['registrierung']}{T}0{T}0{T}0"
        )

    # Empty terminator row (matches reference files)
    lines.append(f"{T}{T}{T}{T}{T}{T}{T}{T}{T}{T}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Digatron clipboard renderer (12-column format matching live system)
# ---------------------------------------------------------------------------


def render_clipboard_text(nexfts: dict, rows: list[dict]) -> str:
    r"""Generate a 12-column tab-delimited text for direct clipboard paste.

    Format is derived from live Digatron clipboard captures (CF_UNICODETEXT):

      Header:  \t\t!\t<title>\t\t\t\t\t\t0\t0\t0
      Steps:   \t<step>\t<label>\t<op>\t<sv>\t<lim>\t<akt>\t<reg>\t\t0\t0\t0
      Trailer: \t\t\t\t\t\t\t\t\t\t\t   (12-col empty row)

    Col 8 is always empty (observed in all 6 snapshots).
    DB-IDs (cols 9-11) are set to 0; Digatron assigns new IDs on paste.
    The Registrierung column (col 7) is left empty because NEXFTS does not
    carry a recording-interval specification – configure in Digatron directly.
    """
    meta = nexfts.get("metadata") or {}
    title = meta.get("description", meta.get("name", "NEXFTS"))
    title = title.split("\n")[0].strip().rstrip(".")

    T = "\t"

    # Merge continuation rows (empty schritt) into the previous step row
    merged: list[dict] = []
    for row in rows:
        if row["schritt"]:  # new step → start fresh
            merged.append(dict(row))
        else:  # continuation → append to last
            last = merged[-1]
            for k in ("sollwert", "limit", "aktion", "registrierung"):
                if row.get(k):
                    sep = r"\r\n"
                    last[k] = (last[k] + sep + row[k]) if last[k] else row[k]

    lines: list[str] = []

    # Header comment row (12 cols)
    lines.append(f"{T}{T}!{T}{title}{T}{T}{T}{T}{T}{T}0{T}0{T}0")

    # Step rows (12 cols)
    for r in merged:
        lines.append(
            f"{T}{r['schritt']}{T}{r['label']}{T}{r['operator']}"
            f"{T}{r['sollwert']}{T}{r['limit']}{T}{r['aktion']}"
            f"{T}{r['registrierung']}{T}{T}0{T}0{T}0"
        )

    # Empty terminator row (12 cols)
    lines.append(f"{T}{T}{T}{T}{T}{T}{T}{T}{T}{T}{T}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Clipboard writer (Windows, pywin32)
# ---------------------------------------------------------------------------


def to_clipboard(text: str) -> None:
    """Copy *text* to the Windows clipboard as CF_UNICODETEXT.

    Requires pywin32:  pip install pywin32
    """
    try:
        import win32clipboard as wc  # type: ignore[import]
        import win32con  # type: ignore[import]
    except ImportError:
        raise SystemExit(
            "[ERROR] pywin32 is required for --clipboard.\n        Install with:  pip install pywin32"
        ) from None

    import time

    for attempt in range(15):
        try:
            wc.OpenClipboard()
            break
        except Exception:
            time.sleep(0.03 * (attempt + 1))
    else:
        raise SystemExit("[ERROR] Cannot open clipboard (locked by another process).")

    try:
        wc.EmptyClipboard()
        wc.SetClipboardData(win32con.CF_UNICODETEXT, text)
    finally:
        wc.CloseClipboard()


# ---------------------------------------------------------------------------
# Expression notes (resolved global_values references)
# ---------------------------------------------------------------------------


def build_notes(steps: list, gv: dict, lang: str) -> list[str]:
    """Generate Markdown notes for each step that uses a symbolic expression."""
    notes: list[str] = []
    for step in steps:
        sid = step["id"]
        stype = step.get("type", "")

        attrs: list[tuple[str, dict]] = []
        if stype == "discharge":
            attrs = [("Current", step.get("current") or {})]
        elif stype == "charge":
            attrs = [("Voltage", step.get("voltage") or {}), ("Current", step.get("current") or {})]

        parts: list[str] = []
        for attr_label, attr in attrs:
            raw = attr.get("value")
            if not isinstance(raw, str):
                continue
            val = eval_val(raw, gv)
            unit = norm_unit(attr.get("unit", ""))
            expr = raw
            for name, num in sorted(gv.items(), key=lambda x: -len(x[0])):
                expr = expr.replace(name, fmt_num(num, lang))
            parts.append(f"`{raw}` = {expr} = **{fmt_num(val, lang)} {unit}** ({attr_label})")

        if parts:
            notes.append(f"> **Step {sid}:** " + "; ".join(parts) + "  ")

    return notes


# ---------------------------------------------------------------------------
# Full Markdown document renderer
# ---------------------------------------------------------------------------


def render_document(nexfts: dict, lang: str, op_map: dict, rows: list[dict]) -> str:
    """Render a complete Markdown document with header, tables, notes, and reference.

    The document text is always in English. Only Digatron-specific column headers
    and operator names follow the --language switch.
    """
    meta = nexfts.get("metadata") or {}
    std = meta.get("standard") or {}
    gv_raw = nexfts.get("global_values") or {}
    gl = nexfts.get("global_limits") or {}
    steps = nexfts.get("steps") or []
    gv = build_globals(gv_raw)

    title = meta.get("description", meta.get("name", "NEXFTS")).split("\n")[0].strip()

    std_ref = ""
    if std.get("clause"):
        std_ref = f"  · Standard: {std['name']}, {std['clause']}"
    elif std.get("name"):
        std_ref = f"  · Standard: {std['name']}"

    lang_lbl = "Deutsch (DE)" if lang == "DE" else "English (EN)"

    lines: list[str] = [
        f"# {title} – Digatron Test Table",
        "",
        f"**Source:** `{meta.get('name', '')}.yaml`{std_ref}  ",
        "**Generated from:** NEXFTS format (Neutral Exchange Format for Battery Test Sequences), "
        f"schema version {nexfts.get('nexfts_schema_version', '?')}  ",
        f"**Operator language:** {lang_lbl}",
        "",
        "---",
        "",
        "## Global Values",
        "",
        "| Symbol   | Value  | Unit    | Description |",
        "|----------|--------|---------|-------------|",
    ]
    for name, entry in gv_raw.items():
        v = fmt_num(gv[name], lang)
        u = norm_unit(entry["unit"])
        d = entry.get("description", "")
        lines.append(f"| {name:<8} | {v:<6} | {u:<7} | {d} |")

    lines += [
        "",
        "---",
        "",
        "## Global Safety Limits",
        "",
        "| Parameter       | Value | Unit    |",
        "|-----------------|-------|---------|",
    ]
    for key, lbl_str in (
        ("max_voltage", "Max. Voltage"),
        ("max_current", "Max. Current"),
        ("max_temperature", "Max. Temperature"),
    ):
        if key in gl:
            v = fmt_num(float(gl[key]["value"]), lang)
            u = norm_unit(gl[key]["unit"])
            lines.append(f"| {lbl_str:<15} | {v:<5} | {u:<7} |")

    lines += ["", "---", "", "## Test Table", "", render_md_table(rows, lang)]

    # expression notes (always English)
    notes = build_notes(steps, gv, lang)
    if notes:
        lines += ["", "---", "", "## Notes (Resolved Expressions)", ""]
        lines += notes

    # translation reference (always English, operator names follow language)
    dch = op_map.get("discharge", "DCH")
    lad = op_map.get("charge", "CHA")
    zyk = op_map.get("cycle", "CYC")

    sv = "Sollwert" if lang == "DE" else "Nominal Value"
    lim = "Limit"
    akt = "Aktion" if lang == "DE" else "Action"

    lines += [
        "",
        "---",
        "",
        "## Translation Reference",
        "",
        "| NEXFTS element        | Digatron column         | Note |",
        "|-----------------------|-------------------------|------|",
        "| `type: rest`          | Operator = **PAU**      | Rest phase, no current |",
        f"| `type: discharge`     | Operator = **{dch}**      | Discharge; current → {sv} |",
        f"| `type: charge`        | Operator = **{lad}**      | Charge; voltage line 1, current line 2 (mandatory!) |",
        f"| `type: begin`         | Operator = **BEG**      | Cycle start; comment → {sv} |",
        f"| `type: cycle`         | Operator = **{zyk}**      | Cycle end; `count *` → {sv} |",
        f"| `type: goto`          | Operator = **GOTO**     | Unconditional jump; target label → {sv} |",
        f"| `type: set`           | Operator = **SET**      | Set temperature; `SetT = x` → {sv} |",
        f"| `type: pause`         | Operator = **INT**      | Operator interrupt; comment → {sv}; wait for manual continue |",
        "| `type: sub`           | Operator = proc. name   | Procedure name replaces operator keyword |",
        f"| `current` (discharge) | {sv:<23} | Resolved numeric value with unit |",
        f"| `voltage` (charge)    | {sv} line 1{' ' * (23 - len(sv) - 7)} | Upper voltage limit (IU charge) |",
        f"| `current` (charge)    | {sv} line 2{' ' * (23 - len(sv) - 7)} | Constant current (mandatory!) |",
        f"| `duration`            | {lim:<23} | Time value in sec / min / h |",
        f"| `limit.voltage`       | {lim:<23} | With comparison operator, e.g. `< 9.5 V` |",
        f"| `limit.current`       | {lim:<23} | With comparison operator, e.g. `< 2.0 A` |",
        f"| `limit.logic: AND`    | {lim:<23} | Conditions joined with ` & ` |",
        f"| `limit.goto`          | {akt:<23} | `GOTO <label>` when limit is reached |",
        f"| `temperature`         | {'–':<23} | **Not** transferred |",
        "",
    ]

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="nexfts-to-digatron",
        description=(
            "Convert a NEXFTS YAML file to Digatron format.\n"
            "\n"
            "Always writes BOTH files from the -o base path:\n"
            "  <stem>.md   Markdown table (documentation)\n"
            "  <stem>.txt  Digatron skill file (tab-delimited, importable)\n"
            "\n"
            "Omit -o to print the Markdown to stdout (dry-run, no files written)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  nexfts-to-digatron -y input.yaml\n"
            "  nexfts-to-digatron -y input.yaml -o output_base\n"
            "  nexfts-to-digatron -y input.yaml -o output_base -l EN\n"
            "  nexfts-to-digatron -y input.yaml -c\n"
        ),
    )
    p.add_argument("-y", "--yaml", required=True, type=Path, help="NEXFTS YAML input file")
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output base path (extension is ignored); writes <path>.md and <path>.txt. "
        "If omitted, Markdown is printed to stdout (dry-run, no files written).",
    )
    p.add_argument(
        "-l", "--language", choices=["DE", "EN"], default="DE", help="Digatron operator language: DE (default) or EN"
    )
    p.add_argument(
        "-c",
        "--clipboard",
        action="store_true",
        default=False,
        help=(
            "Copy the skill-file text directly to the Windows clipboard "
            "(12-column format, CF_UNICODETEXT). "
            "Paste immediately into the Digatron BM system with Ctrl+V. "
            "Requires pywin32 (pip install pywin32). "
            "Can be combined with -o."
        ),
    )
    args = p.parse_args(argv)

    try:
        nexfts = yaml.safe_load(args.yaml.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"[ERROR] File not found: {args.yaml}", file=sys.stderr)
        return 2
    except yaml.YAMLError as exc:
        print(f"[ERROR] YAML parse error: {exc}", file=sys.stderr)
        return 2

    lang = args.language
    op_map = OP_DE if lang == "DE" else OP_EN
    gv = build_globals(nexfts.get("global_values") or {})
    steps = nexfts.get("steps") or []
    targets = collect_targets(steps)

    # Build rows once – shared by both renderers
    rows: list[dict] = []
    for step in steps:
        rows.extend(build_rows(step, gv, lang, op_map, targets))

    if args.output is None:
        # Dry-run: print Markdown to stdout (UTF-8 to avoid cp1252 issues on Windows)
        sys.stdout.buffer.write((render_document(nexfts, lang, op_map, rows) + "\n").encode("utf-8"))
        if args.clipboard:
            cb_text = render_clipboard_text(nexfts, rows)
            to_clipboard(cb_text)
            print("[OK] Copied to clipboard – paste into Digatron with Ctrl+V")
        return 0

    # Derive both paths from the given base path (extension is replaced)
    base = args.output.with_suffix("")
    md_path = base.with_suffix(".md")
    txt_path = base.with_suffix(".txt")

    md_path.write_text(render_document(nexfts, lang, op_map, rows), encoding="utf-8")
    txt_path.write_text(render_skill_file(nexfts, rows), encoding="utf-8")

    print(f"[OK] Markdown  -> {md_path}")
    print(f"[OK] Skill file -> {txt_path}")

    if args.clipboard:
        cb_text = render_clipboard_text(nexfts, rows)
        to_clipboard(cb_text)
        print("[OK] Copied to clipboard – paste into Digatron with Ctrl+V")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
