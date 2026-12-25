# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6 (6.2, 6.3): the pure rule logic of the standing screen-rule and grid-replay GUI checks.

No Qt or FoamCAD imports: the two live checks (``w6_screen_rules_gui_check.py``, ``w6_grid_replay_gui_check.py``)
read the window through the MCP input tools and hand plain dicts to the functions here, which the unit tests
(``test_w6_rules.py``) cover without a GUI.

Which tools are checked comes from the ribbon spec: every control whose facade operation has an input kind in
``PICK_BY_FACADE`` (the tools that take a pick and a typed value). A control with another operation is listed as
not covered, never silently dropped.
"""
from __future__ import annotations

import re

#: rule id -> (what it asserts, the register rows it guards). A failed rule names its rows in the [FAIL] line.
RULES = {
    "R1": ("the canvas label and the panel field show the same value", ()),
    "R2": ("the tool bar and the options dock do not cover the selection or the handle", ()),
    "R3": ("a drag changes the value, or the status line says why it cannot", ()),
    "R4": ("the tool opens at its default, not at the previous run's value", ("BUG-3556",)),
    "R5": ("the handle is on the picked geometry and follows the value", ("BUG-3555", "BUG-3570")),
    "R6": ("no 'rolled back' status for a step that was kept", ("BUG-3571",)),
    "R7": ("every option is reachable, or the wheel scrolls the panel", ("BUG-3560",)),
    "R8": ("no Python exception text in the status line", ("BUG-3554",)),
}

#: facade operation -> what the check picks before opening the tool (on the fixture box / cylinder / sketch).
PICK_BY_FACADE = {
    "DIRECT.PULL.PLANAR": "face",
    "DIRECT.PULL.CYLINDRICAL": "cyl_face",
    "DIRECT.PULL.UP_TO": "face",
    "DIRECT.PULL.EDGE_ROUND": "edge",
    "DIRECT.PULL.CONICAL": "face",
    "DIRECT.MOVE.FACE": "face",
    "DIRECT.MOVE.BODY": "body",
    "DIRECT.FILL.FACE_SET": "face",
    "DIRECT.COMBINE.MERGE": "two_bodies",
    "DIRECT.COMBINE.SUBTRACT": "two_bodies",
    "DIRECT.COMBINE.INTERSECT": "two_bodies",
    "DIRECT.SPLIT.BODY": "body",
    "DIRECT.REPLACE_FACE.ANALYTIC": "face",
    "DIRECT.OFFSET.FACE": "face",
    "CAD.FILLET": "edge",
    "CAD.CHAMFER": "edge",
    "CAD.DRAFT": "face",
    "CAD.SHELL": "face",
    "CAD.MIRROR": "body",
    "CAD.PATTERN.LINEAR": "body",
    "CAD.PATTERN.CIRCULAR": "body",
    "CAD.SCALE": "body",
    "CAD.PRIMITIVE.CREATE": "none",
    "CAD.PAD": "sketch",
    "CAD.POCKET": "sketch",
    "CAD.REVOLVE": "sketch",
    "DIRECT.PULL.SKETCH_REGION": "sketch",
}

#: ribbon action -> pick, where the action's facade operation is shared with a tool that picks differently.
PICK_BY_ACTION = {
    "FoamCAD_DirectEditRelations": "cyl_face",  # DIRECT.MOVE.FACE, but it moves a hole or boss wall
}

#: Status-bar labels that are not the tool's text: the progress label of the harness's own MCP request.
NOT_TOOL_TEXT = ("FoamCAD agent",)


def value_tools(buttons):
    """[(action, label, facade, pick)] of the ribbon controls the rules cover, in ribbon order, one per action.
    *buttons*: ``ribbon_spec.iter_buttons()`` rows (tab, group, button)."""
    seen, out = set(), []
    for _tab, _group, button in buttons:
        pick = PICK_BY_ACTION.get(button.action) or PICK_BY_FACADE.get(button.facade)
        if pick is None or button.action in seen or button.status == "native":
            continue
        seen.add(button.action)
        out.append((button.action, button.label, button.facade, pick))
    return out


def not_covered(buttons):
    """Sorted facade operations of ribbon controls with an operation the rules have no pick for."""
    return sorted({b.facade for _t, _g, b in buttons if b.facade and b.facade not in PICK_BY_FACADE})


def select_shard(tools, wanted):
    """The part of *tools* (rows whose [0] is the action) named by *wanted*: '' or None for all, 'i/n' for the
    i-th of n round-robin shards (1-based), else a list of actions or labels split by ',' or '+' (case
    folded; '+' passes through a cmd.exe argument)."""
    wanted = (wanted or "").strip()
    if not wanted:
        return list(tools)
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", wanted)
    if m:
        i, n = int(m.group(1)), int(m.group(2))
        if not 1 <= i <= n:
            raise ValueError("shard %s: i must be 1..n" % wanted)
        return [t for k, t in enumerate(tools) if k % n == i - 1]
    names = {w.strip().lower() for w in re.split(r"[,+]", wanted) if w.strip()}
    return [t for t in tools if t[0].lower() in names or (len(t) > 1 and str(t[1]).lower() in names)]


# ---------------------------------------------------------------------------------------------- text rules

_PY_TEXT = [
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r"\bFile \"[^\"]+\", line \d+"),
    re.compile(r"\b(?:Type|Attribute|Key|Index|Value|Name|Runtime|Assertion|ZeroDivision|Import|Lookup|"
               r"NotImplemented|Unbound(?:Local)?|OS|Standard_\w*|Part\.OCC)Error\b"),
    re.compile(r"\b\w+Exception\b"),
    re.compile(r"'NoneType' object"),
    re.compile(r"object has no attribute '"),
    re.compile(r"takes \d+ positional arguments? but \d+ (?:was|were) given"),
    re.compile(r"\bunsupported operand type"),
    re.compile(r"\b(?:tuple|list|string|dict) index out of range"),
    re.compile(r"<(?:foamcad|Gui|Part|App)\.[\w.]+ object at 0x[0-9a-fA-F]+>"),
]


def python_text(text):
    """The first fragment of Python exception text in *text* (status line, panel message), or None."""
    text = str(text or "")
    for pattern in _PY_TEXT:
        m = pattern.search(text)
        if m:
            return m.group(0)
    return None


_ROLLED = re.compile(r"roll(?:ed)?[\s_-]*back", re.I)


def says_rolled_back(text):
    """Does *text* tell the user the step was rolled back (``ROLLED_BACK``, "rolled back")?"""
    return bool(_ROLLED.search(str(text or "")))


def status_texts(state):
    """Every user-facing status string of a ui_state reply: the status bar message, its labels, panel messages."""
    out = []
    bar = (state or {}).get("status_bar") or {}
    if bar.get("message") and str(bar["message"]) not in NOT_TOOL_TEXT:
        out.append(str(bar["message"]))
    out += [str(x) for x in bar.get("labels") or [] if x and str(x) not in NOT_TOOL_TEXT]
    panel = (state or {}).get("panel") or {}
    for m in panel.get("messages") or []:
        text = m.get("text") if isinstance(m, dict) else m
        if text:
            out.append(str(text))
    return out


# ---------------------------------------------------------------------------------------------- number rules

_NUMBER = re.compile(r"[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?")


def number(value):
    """The first number in *value* ('12.5 mm', '-3,0°', 4.0) as a float, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = _NUMBER.search(str(value or ""))
    return float(m.group(0).replace(",", ".")) if m else None


def same_number(a, b, tol=1e-6):
    """Do *a* and *b* show the same number (shown precision aside: up to half the last shown decimal)?"""
    x, y = number(a), number(b)
    if x is None or y is None:
        return False
    return abs(x - y) <= max(tol, 0.5 * 10 ** -min(_decimals(a), _decimals(b)) + 1e-12)


def _decimals(value):
    if not isinstance(value, str):
        return 6
    m = _NUMBER.search(value)
    if not m:
        return 6
    text = m.group(0).split("e")[0].split("E")[0].replace(",", ".")
    return len(text.split(".")[1]) if "." in text else 0


# ---------------------------------------------------------------------------------------------- geometry rules

def bounds(points):
    """[left, top, right, bottom] of 2-D *points*, or None for none."""
    pts = [p for p in points or [] if p is not None]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def inside(point, box, slack=0.0):
    """Is *point* (x, y) inside *box* [left, top, right, bottom] grown by *slack* pixels?"""
    if point is None or box is None:
        return False
    return box[0] - slack <= point[0] <= box[2] + slack and box[1] - slack <= point[1] <= box[3] + slack


def zero_point(handle, value):
    """Where a linear *handle* of a ui_state row stood at value 0: it is drawn at its pick plus *value* mm (BUG-3555:
    the handle follows the value, the default included), so its start is that far back along ``increase``."""
    centre, step, scale = handle.get("centre"), handle.get("increase"), handle.get("pixels_per_mm")
    if not centre or not step or not scale or not value:
        return centre
    return [centre[0] - step[0] * value * scale, centre[1] - step[1] * value * scale]


def follows(before, after, delta_value, pixels_per_mm, rel=0.35, floor=4.0, pixels_per_mm_after=None):
    """Did a handle drawn at *before* move to *after* (view pixels) as its value changed by *delta_value* mm?
    Expected travel is |delta| * pixels_per_mm (the mean of the scale at both ends when *pixels_per_mm_after* is
    given: a perspective view changes it along the way); within *rel* of it, give or take 2 pixels of rounding.
    True when no move is expected (edge-on handle, no scale, under *floor* pixels)."""
    if before is None or after is None:
        return False
    if not pixels_per_mm or not delta_value:
        return True
    scale = (pixels_per_mm + pixels_per_mm_after) / 2.0 if pixels_per_mm_after else pixels_per_mm
    want = abs(delta_value) * scale
    got = ((after[0] - before[0]) ** 2 + (after[1] - before[1]) ** 2) ** 0.5
    if want < floor:
        return True
    return abs(got - want) <= rel * want + 2.0


def below_fold(fields, top, bottom):
    """Labels of the shown fields of a panel whose rectangle is not wholly inside the band [top, bottom]."""
    out = []
    for f in fields or []:
        if f.get("visible") is False or f.get("kind") in (None,):
            continue
        rect = f.get("full_rect") or f.get("rect")
        if not rect:
            continue
        if rect[1] < top - 1 or rect[1] + rect[3] > bottom + 1:
            out.append(str(f.get("field") or f.get("label") or f.get("objectName") or "?"))
    return out


def handle_options(handles):
    """{option: handle row} of the linear/angle handles of a ui_state ``handles`` list (first row per option)."""
    out = {}
    for h in handles or []:
        if h.get("option") and h.get("option") not in out:
            out[h["option"]] = h
    return out


def field_by_key(fields, key):
    """The panel field row of facade key *key* (its ``field``), else None."""
    return next((f for f in fields or [] if f.get("field") == key), None)


def test_value(current, kind="length"):
    """A value to type that differs from *current* and is small enough for the fixture box (40x30x20 mm)."""
    cur = number(current) or 0.0
    if kind == "angle":
        return 7.0 if abs(cur - 7.0) > 1e-6 else 9.0
    return 3.0 if abs(cur - 3.0) > 1e-6 else 2.0


# ---------------------------------------------------------------------------------------------- failure text

def fail_label(rule, tool, text, bugs=None):
    """'[R4 BUG-3556] Pull: <text>': the rule, the rows it guards (or *bugs*), the tool, what was seen."""
    rows = tuple(bugs) if bugs is not None else RULES[rule][1]
    head = " ".join((rule,) + rows)
    return "[%s] %s: %s" % (head, tool, text)


# ---------------------------------------------------------------------------------------------- grid replay

#: The fixture's aligned body kinds (fixtures/BODIES.md): label -> grid column.
KINDS = {
    "K01_box": "primitive", "K02_cyl": "primitive", "K03_extrude": "extrusion", "K04_revolve": "revolve",
    "K05_loft": "loft/sweep", "K06_sweep": "loft/sweep", "K07_fused": "fused", "K08_shell": "shelled",
    "K09_mirror": "mirrored", "K10_linpat": "patterned", "K11_circpat": "patterned", "K12_movedcopy": "moved/rotated",
    "K13_scaled": "scaled", "K14_step": "imported", "K15_surface": "surface", "K16_sketch": "sketch region",
}

#: Open GRID.md rows a grid cell may hit (tool action -> {kind label: rows}), from GRID.md 2026-11-24 FAIL cells.
#: Only an annotation for a red cell: whether the row is still open is the register's business.
GRID_ROWS = {
    "FoamCAD_Pull": {"K03_extrude": ("BUG-3680",), "K04_revolve": ("BUG-3554",), "K07_fused": ("BUG-3683",),
                     "K09_mirror": ("BUG-3554",), "K10_linpat": ("BUG-3625",), "K11_circpat": ("BUG-3625",),
                     "K16_sketch": ("BUG-3730",)},
    "FoamCAD_PullRadius": {"K04_revolve": ("BUG-3554",), "K10_linpat": ("BUG-3625",), "K11_circpat": ("BUG-3625",)},
    "FoamCAD_DirectPullUpTo": {"K03_extrude": ("BUG-3878",), "K04_revolve": ("BUG-3878",), "K08_shell": ("BUG-3878",),
                               "K09_mirror": ("BUG-3878",), "K12_movedcopy": ("BUG-3879",),
                               "K13_scaled": ("BUG-3878",)},
    "FoamCAD_MoveFace": {"K03_extrude": ("BUG-3680",), "K04_revolve": ("BUG-3554",), "K07_fused": ("BUG-3683",),
                         "K09_mirror": ("BUG-3554",), "K10_linpat": ("BUG-3782",), "K11_circpat": ("BUG-3782",),
                         "K15_surface": ("BUG-3782",)},
    "FoamCAD_DirectMoveBody": {"K03_extrude": ("BUG-3679",), "K05_loft": ("BUG-3681",), "K09_mirror": ("BUG-3625",)},
    "FoamCAD_Fill": {"K02_cyl": ("BUG-3733",), "K08_shell": ("BUG-3895",), "K09_mirror": ("BUG-3554",),
                     "K14_step": ("BUG-3733",)},
    "FoamCAD_Shell": {"K07_fused": ("BUG-3913",), "K10_linpat": ("BUG-3893",), "K11_circpat": ("BUG-3893",),
                      "K15_surface": ("BUG-3713",), "K16_sketch": ("BUG-3713",)},
    "FoamCAD_Mirror": {"K03_extrude": ("BUG-3624",), "K14_step": ("BUG-3716",)},
    "FoamCAD_PatternLinear": {k: ("BUG-3718",) for k in KINDS if k not in ("K15_surface", "K16_sketch")},
    "FoamCAD_PatternCircular": {"K03_extrude": ("BUG-3722",), "K15_surface": ("BUG-3941",)},
    "FoamCAD_DirectReplaceFace": {"K04_revolve": ("BUG-3554",), "K09_mirror": ("BUG-3554",),
                                  "K10_linpat": ("BUG-3892",), "K11_circpat": ("BUG-3892",)},
    "FoamCAD_OffsetFace": {"K04_revolve": ("BUG-3554",), "K09_mirror": ("BUG-3554",), "K10_linpat": ("BUG-3892",),
                           "K11_circpat": ("BUG-3892",)},
}


def grid_rows(action, kind):
    """The GRID.md rows of cell (*action*, *kind*), () when the cell passed there or is not listed."""
    return tuple(GRID_ROWS.get(action, {}).get(kind, ()))


def inventory_diff(before, after, tol=1e-6):
    """{name: (before, after)} of objects whose (volume, faces, bbox, valid) row differs between two inventories
    ({name: (volume, faces, (6 bbox numbers), valid)}); numbers compare to *tol* relative."""
    out = {}
    for name in set(before) | set(after):
        a, b = before.get(name), after.get(name)
        if not _same_row(a, b, tol):
            out[name] = (a, b)
    return out


def _same_row(a, b, tol):
    if a is None or b is None:
        return a is b
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if isinstance(x, (tuple, list)) and isinstance(y, (tuple, list)):
            if len(x) != len(y) or any(abs(float(p) - float(q)) > tol * max(1.0, abs(float(q))) for p, q in zip(x, y)):
                return False
        elif isinstance(x, float) or isinstance(y, float):
            if x is None or y is None or abs(float(x) - float(y)) > tol * max(1.0, abs(float(y))):
                return False
        elif x != y:
            return False
    return True


def grade_cell(*, opened, refusal, committed, changed, undo_exact, internal):
    """One grid cell's grade from what the replay saw: 'PASS', 'REFUSED-plain', 'N/A' or 'FAIL: <why>'.

    *opened*: the tool opened its panel; *refusal*: refusal text shown instead (dialog or status), or '';
    *committed*: Done added one undo step; *changed*: the commit changed the target's geometry or added a body;
    *undo_exact*: one undo restored the inventory exactly; *internal*: Python or op-id text the user saw, or ''."""
    if internal:
        return "FAIL: internal text shown: %s" % internal
    if refusal and not committed:
        return "REFUSED-plain"
    if not opened:
        return "FAIL: the tool opened no panel and said nothing"
    if not committed:
        return "FAIL: Done added no undo step and said nothing"
    if not changed:
        return "FAIL: the step was kept but the geometry did not change"
    if not undo_exact:
        return "FAIL: one undo did not restore the document"
    return "PASS"


#: An op id or facade state word in user text counts as internal (GRID.md legend, BUG-3928 prefix excepted).
_INTERNAL = re.compile(r"\b(?:CAD|DIRECT|SEM|PARAM|QUERY)\.[A-Z_]+(?:\.[A-Z_]+)+\b|\bROLLED_BACK\b|\bCOMMITTED\b")


#: Kernel wording that must never reach a refusal (BUG-4543): OCCT exception and class names.
_KERNEL = re.compile(r"\bNull shape\b|\bStdFail\w*|\bStandard_\w+|\bBRep_API\b|\bBOPAlgo_\w+|\bMultiFusion failed\b")


def kernel_text(text):
    """The OCCT wording in a user text ("Null shape", "StdFail_NotDone"...), else None (BUG-4543)."""
    m = _KERNEL.search(str(text or ""))
    return m.group(0) if m else None


#: Intersect / Subtract on bodies that do not overlap: both must say so in the same words (BUG-4544).
NO_OVERLAP_WORDS = ("does not overlap",)  # the status bar cuts the text at ~90 chars, so only the lead phrase


def intersect_wording_problem(action, text):
    """BUG-4544: an Intersect refusal that reports an empty result instead of saying the bodies do not overlap (as
    Subtract does), else None."""
    if action != "FoamCAD_DirectCombineIntersect" or not text:
        return None
    low = str(text).lower()
    if "no solids" in low or ("overlap" in low and not all(w in low for w in NO_OVERLAP_WORDS)):
        return "Intersect refusal %r does not use Subtract's words %s" % (str(text)[:120], NO_OVERLAP_WORDS)
    return None


def internal_text(text):
    """Python exception text, or a facade op id / state word, in user text (the BUG-3928 'Not applied: <op>:'
    prefix is allowed), else None."""
    py = python_text(text)
    if py:
        return py
    body = re.sub(r"Not applied: [A-Z_.]+:\s*", "", str(text or ""))
    m = _INTERNAL.search(body)
    return m.group(0) if m else None
