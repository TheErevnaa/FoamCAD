# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-D: cases and fixtures of the Surface, Repair and Regions live checks (MCP input tools only).

Rows: BUG-2777 (PLAN-023 L3-013: 208 keys of 69 operations with no GUI control), BUG-3030 (Offset Curve opened
with distance 5 and collapsed a 20 x 5 rectangle), BUG-3032 (Fix All recalled tolerance 1.01 mm over the maximum
deviation 0.1 mm, so every run was rolled back), ledger T350 Bulk Rename and T360 Check References (gui PARTIAL:
Done had nothing to do on the audit fixture).

Each tool is opened by clicking its ribbon control with the fixture selected; ui_state reads the panel and every
key the lane gives a control (an Advanced-group control counts, collapsed or not) must be a field of it. Keys set
from picks, keys the operation refuses and the MCP-only keys (D8) are listed in W3/D/coverage.csv, not here.
Behaviour cells type, tick, click and press keys through input_pointer / input_keys and read the undo count.

Test set-up that is not the tool under test: fixtures are Part features built on the GUI thread, regions are made
through session_execute, the Fix All memory is seeded through the preference store (as an earlier session left
it), and Mesh to Solid's native file dialog is answered by a stub returning a handwritten ASCII STL cube.
Runs from Test/bug2777_surface_repair_regions_keys_p24_gui_check.py (`scenario`: the keys) and
Test/bug3030_3032_regions_p24_gui_check.py (`behaviour`: the rows' cells), one 900 s session each.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

REPAIR_TOL = ["name", "policy", "tolerance", "max_deviation"]
SURFACE = [
    ("Spline", "FoamCAD_CurveSpline", [], ["name"]),
    ("Iso Curve", "FoamCAD_CurveIso", ["Plate.Face1"], ["name"]),
    ("Project", "FoamCAD_CurveProject", [], ["name"]),
    ("Curve Intersect", "FoamCAD_CurveIntersect", [], ["name"]),
    ("Blend Curve", "FoamCAD_CurveBlend", ["L1.Edge1", "L2.Edge1"], ["name"]),
    ("Mesh Section", "FoamCAD_CurveMeshSection", ["Box"], ["name"]),
    ("Offset Curve", "FoamCAD_CurveOffset", ["Rect"], ["name"]),
    ("Curve on Surface", "FoamCAD_CurveOnSurface", ["Plate.Face1"], ["name"]),
    ("Trim Curve", "FoamCAD_CurveTrim", [], ["name"]),
    ("Blend Surface", "FoamCAD_SurfaceBlend", [], ["name"]),
    ("Boundary Surface", "FoamCAD_SurfaceBoundary", [], ["name"]),
    ("Deform", "FoamCAD_SurfaceDeform", ["Plate"], ["name"]),
    ("Delete Face", "FoamCAD_SurfaceDeleteFace", ["OpenBox.Face1"], ["name"]),
    ("Deviation", "FoamCAD_SurfaceDeviation", [], ["points"]),
    ("Extend", "FoamCAD_SurfaceExtend", ["Plate.Edge1"], ["name"]),
    ("Fair", "FoamCAD_SurfaceFair", ["Plate.Face1"], ["name"]),
    ("Surface Fill", "FoamCAD_SurfaceFill", [], ["name"]),
    ("Flatten", "FoamCAD_SurfaceFlatten", ["Plate.Face1"], ["name"]),
    ("Match", "FoamCAD_SurfaceMatch", [], ["name"]),
    ("Network", "FoamCAD_SurfaceNetwork", [], ["name", "max_degree", "max_segments", "tolerance_3d",
                                                "tolerance_g1"]),
    ("Offset Surface", "FoamCAD_SurfaceOffset", [], ["name"]),
    ("Orient", "FoamCAD_SurfaceOrient", ["Plate"], ["name"]),
    ("Planar", "FoamCAD_SurfacePlanar", ["Rect"], ["name"]),
    ("Profile", "FoamCAD_SurfaceProfile", [], ["name"]),
    ("Rebuild", "FoamCAD_SurfaceRebuild", ["Plate.Face1"], ["name"]),
    ("Ruled", "FoamCAD_SurfaceRuled", [], ["name"]),
    ("Sew", "FoamCAD_SurfaceSew", ["Plate", "Plate2"], ["name"]),
    ("Two-Rail Sweep", "FoamCAD_SurfaceSweep2", [], ["name"]),
    ("Symmetric", "FoamCAD_SurfaceSymmetric", ["Plate"], ["name"]),
    ("To NURBS", "FoamCAD_SurfaceToNurbs", ["Plate"], ["name"]),
    ("Transform", "FoamCAD_SurfaceTransform", ["Plate"], ["name"]),
    ("Trim Surface", "FoamCAD_SurfaceTrim", [], ["name"]),
    ("Untrim", "FoamCAD_SurfaceUntrim", ["Plate.Face1"], ["name"]),
    # the other buttons of the lane's ledger rows (their operation's keys: every one a control)
    ("Polyline", "FoamCAD_CurvePolyline", [], ["name"]),
    ("Helix", "FoamCAD_CurveHelix", [], ["name"]),
    ("Stations", "FoamCAD_CurveStations", ["Box"], ["name"]),
    ("Thicken", "FoamCAD_SurfaceThicken", ["Plate"], ["offset1", "offset2", "reverse", "tolerance"]),
    ("Quality Report", "FoamCAD_QualityReport", ["Box"], ["g0_tolerance", "g1_tolerance", "max_edges"]),
]
REPAIR = [
    ("Check Geometry", "FoamCAD_PrepAnalyze", ["min_feature", "surface_quality", "samples", "min_draft",
                                               "pull_direction", "reference"]),
    ("Fill All Holes", "FoamCAD_PrepFillHoles", REPAIR_TOL),
    ("Fix All", "FoamCAD_RepairFixAll", ["tolerance", "max_deviation", "name", "min_feature"]),
    ("Inexact Edges", "FoamCAD_PrepFixInexactEdges", ["name", "policy"]),
    ("Fix Topology", "FoamCAD_PrepFixTopology", REPAIR_TOL),
    ("Heal", "FoamCAD_PrepHeal", ["name", "policy"]),
    ("Merge Faces", "FoamCAD_PrepMergeFaces", ["name", "policy", "max_deviation"]),
    ("Fix Orientation", "FoamCAD_OrientFix", ["name"]),
    ("Duplicates", "FoamCAD_PrepRemoveDuplicates", REPAIR_TOL + ["angular_tolerance"]),
    ("Extra Edges", "FoamCAD_PrepRemoveExtraEdges", REPAIR_TOL + ["angular_tolerance"]),
    ("Small Faces", "FoamCAD_PrepRemoveSmall", ["name", "policy", "tolerance", "faces"]),
    ("Stitch", "FoamCAD_PrepSew", REPAIR_TOL),
    ("Simplify", "FoamCAD_PrepSimplify", ["name", "policy", "max_deviation"]),
]
REGIONS = [
    ("Boundary Group", "FoamCAD_BoundaryGroup", ["Duct.Face5"], ["description", "intent"]),
    ("Cell-Zone Intent", "FoamCAD_CellZoneIntent", ["Duct"], ["description", "intent"]),
    ("Face-Zone Intent", "FoamCAD_FaceZoneIntent", ["Duct.Face3"], ["description", "intent"]),
    ("Interface Pair", "FoamCAD_CreateInterface", [], ["description", "export_name", "intent", "role", "members"]),
    ("Review List", "FoamCAD_ReviewQueue", [], ["state"]),
    ("Save Selection", "FoamCAD_SaveSelection", ["Box.Face1"], ["description"]),
    ("Name Surface", "FoamCAD_NameSurface", ["Box.Face2"], ["description", "intent", "remainder_of"]),
    ("Split Region", "FoamCAD_SplitRegion", ["Duct.Face4"], ["description", "export_name", "intent", "role"]),
    ("Validate Names", "FoamCAD_ValidateNames", [], ["stage", "require_fluid_volume"]),
    ("Name Volume", "FoamCAD_NameVolume", ["Box"], ["description", "lock_after_review"]),
    ("Check References", "FoamCAD_CheckReferences", [], ["region"]),
    ("Bulk Rename", "FoamCAD_BulkRename", [], ["start", "step", "overwrite"]),
    ("Periodic Pair", "FoamCAD_CreatePeriodicInterface", [], ["description", "export_name", "intent", "role",
                                                               "members"]),
]
CHECK_DOCK = "FoamCADRepairCheck"
CHECK_KEYS = ["min_feature", "surface_quality", "samples", "min_draft", "pull_direction", "reference"]
RULE_KEYS = ["target", "entity_kind", "name", "max_area", "normal_parallel_to", "min_area", "min_radius", "max_radius",
             "internal", "surface_type"]
STL = """solid cube
facet normal 0 0 -1
outer loop
vertex 0 0 0
vertex 0 10 0
vertex 10 10 0
endloop
endfacet
facet normal 0 0 -1
outer loop
vertex 0 0 0
vertex 10 10 0
vertex 10 0 0
endloop
endfacet
facet normal 0 0 1
outer loop
vertex 0 0 10
vertex 10 0 10
vertex 10 10 10
endloop
endfacet
facet normal 0 0 1
outer loop
vertex 0 0 10
vertex 10 10 10
vertex 0 10 10
endloop
endfacet
facet normal 0 -1 0
outer loop
vertex 0 0 0
vertex 10 0 0
vertex 10 0 10
endloop
endfacet
facet normal 0 -1 0
outer loop
vertex 0 0 0
vertex 10 0 10
vertex 0 0 10
endloop
endfacet
facet normal 0 1 0
outer loop
vertex 0 10 0
vertex 0 10 10
vertex 10 10 10
endloop
endfacet
facet normal 0 1 0
outer loop
vertex 0 10 0
vertex 10 10 10
vertex 10 10 0
endloop
endfacet
facet normal -1 0 0
outer loop
vertex 0 0 0
vertex 0 0 10
vertex 0 10 10
endloop
endfacet
facet normal -1 0 0
outer loop
vertex 0 0 0
vertex 0 10 10
vertex 0 10 0
endloop
endfacet
facet normal 1 0 0
outer loop
vertex 10 0 0
vertex 10 10 0
vertex 10 10 10
endloop
endfacet
facet normal 1 0 0
outer loop
vertex 10 0 0
vertex 10 10 10
vertex 10 0 10
endloop
endfacet
endsolid cube
"""


# ---- fixtures (GUI thread)
def rect(P, V):
    return P.makePolygon([V(100, 0, 0), V(120, 0, 0), V(120, 5, 0), V(100, 5, 0), V(100, 0, 0)])


def open_box(P, V):
    return P.makeShell(P.makeBox(20, 20, 10, V(200, 0, 0)).Faces[1:])


def loose(x):
    return lambda P, V: P.Compound(P.makeBox(10, 10, 10, V(x, 0, 0)).Faces)


def names(doc):
    return [o.Name for o in doc.Objects]


def note(field):
    def read(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADFieldError_" + field)
        return label.text() if label is not None and label.isVisible() else None
    return read


def edge_lengths(name):
    def read(doc):
        obj = doc.getObject(name)
        return sorted(round(e.Length, 3) for e in obj.Shape.Edges) if obj is not None else None
    return read


def wait_undo(live, want, seconds=20.0):
    end = time.monotonic() + seconds
    while True:
        now = live.undo() or 0
        if now >= want or time.monotonic() > end:
            return now
        time.sleep(0.4)


def choose(live, key, text, shown=None):
    """Pick *text* in the choice field *key*: click the box (its list pops up), click the entry (*shown*: the
    words on it, where they are not the value)."""
    name, f = live.scroll_to(key)
    if f is None:
        return False
    for _ in range(3):
        live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                 wait_ms=500)
        live.ptr(action="click", item=shown or text, wait_ms=500)
        if str((live.field(key) or {}).get("value")) == text:
            return True
        live.keys("Escape", wait_ms=200) if live.ui().get("menus") else None
    return False


# ---- BUG-2777: a control for every key
def keys_cases(live, lane):
    for label, action, sel, keys in SURFACE:
        L.keys_case(live, lane, label, action, keys, select=sel)
    for label, action, keys in REPAIR:
        L.keys_case(live, lane, label, action, keys, select=["Box"])
    for label, action, sel, keys in REGIONS:
        L.keys_case(live, lane, label, action, keys, select=sel)
    live.esc_to_idle()
    live.select()
    live.open_tool("FoamCAD_DirectSelectByRule")
    panel = live.panel("FoamCADSelectionRules")
    lane.note("Selection Rules: fields=%s" % sorted(live.field_keys(panel)))
    for key in RULE_KEYS:
        lane.check(live.has_key(key, panel), "Selection Rules: the dock has a control for '%s'" % key)
    toggle = next((f for f in panel.get("fields") or [] if f.get("objectName") == "FoamCADRulesAdvanced"), None)
    lane.check(toggle is not None and not toggle.get("value"),
               "Selection Rules: the Advanced filters group opens collapsed", str(toggle)[:200])
    live.gui(close_dock("FoamCADSelectionRules"))
    repair_check(live, lane)
    mesh_to_solid(live, lane)


def repair_check(live, lane):
    """Repair > Check: its own dock (not the options panel); PREP.ANALYZE's keys in its Advanced group."""
    live.esc_to_idle()
    live.select("Box")
    live.open_tool("FoamCAD_RepairCheck")
    time.sleep(1.0)
    panel = live.panel(CHECK_DOCK)
    lane.note("Repair Check: fields=%s" % sorted(live.field_keys(panel)))
    for key in CHECK_KEYS:
        lane.check(live.has_key(key, panel), "Repair Check: the dock has a control for '%s'" % key)
    toggle = next((f for f in panel.get("fields") or [] if f.get("objectName") == "FoamCADRepairAdvanced"), None)
    lane.check(toggle is not None and not toggle.get("value"), "Repair Check: the Advanced group opens collapsed",
               str(toggle)[:200])
    live.gui(close_dock(CHECK_DOCK))


def close_dock(name):
    def close(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, name)
        if dock is not None:
            dock.close()
        return dock is not None
    return close


def mesh_to_solid(live, lane):
    stl = live.folder / "cube.stl"
    stl.write_text(STL, encoding="ascii")

    def stub(_doc):
        hits = [m for name, m in list(sys.modules.items()) if name.endswith("options_host") and m is not None
                and hasattr(m, "file_dialog")]
        for m in hits:
            m.__dict__.setdefault("_w3d_file_dialog", m.file_dialog)
            m.file_dialog = lambda *a, **k: str(stl)
        return len(hits)

    def unstub(_doc):
        for name, m in list(sys.modules.items()):
            if name.endswith("options_host") and m is not None and "_w3d_file_dialog" in m.__dict__:
                m.file_dialog = m.__dict__.pop("_w3d_file_dialog")

    lane.note("Mesh to Solid: file dialog stubbed in %s module(s) (test set-up)" % live.gui(stub))
    try:
        L.keys_case(live, lane, "Mesh to Solid", "FoamCAD_MeshToSolid", REPAIR_TOL, select=[])
    finally:
        live.gui(unstub)


# ---- BUG-3030: Offset Curve on a 20 x 5 rectangle
def offset_curve(live, lane):
    live.esc_to_idle()
    live.select("Rect")
    live.open_tool("FoamCAD_CurveOffset")
    f = live.field("distance") or {}
    value = str(f.get("value"))
    try:
        number = float(value.split()[0].replace(",", "."))
    except (ValueError, IndexError):
        number = None
    lane.check(number is not None and 0 < number < 2.5,
               "BUG-3030: Offset Curve opens on a 20 x 5 rectangle with a distance under half its width (2.5)",
               "distance=%r" % value)
    before, objects = live.undo() or 0, live.gui(names)
    live.keys("Return", wait_ms=1500)  # PLAN-027 D5: the first Enter on untouched defaults asks, the next commits
    lane.check((live.undo() or 0) == before, "D5: the first Enter on untouched defaults commits nothing",
               "undo %s->%s" % (before, live.undo()))
    live.keys("Return", wait_ms=1500)
    after = wait_undo(live, before + 1)
    made = [n for n in live.gui(names) if n not in objects]
    lengths = live.gui(edge_lengths(made[-1])) if made else None
    lane.check(after == before + 1 and bool(made) and bool(lengths) and min(lengths) > 0.5,
               "BUG-3030: the second Enter commits one undo step and the offset rectangle keeps every side",
               "undo %s->%s made=%s edge lengths=%s" % (before, after, made, lengths))
    live.shot("bug3030-offset")
    live.esc_to_idle()


# ---- BUG-3032: Fix All tolerance against its maximum deviation
def seed_fix_memory(_doc):
    import json
    import FoamApp
    memory = {"carry": {"tolerance": ["length", [1.01, "mm"]]}, "before": {"tolerance": [0.01, "mm"]}}
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/ToolOptions").SetString(
        "RepairFix", json.dumps(memory))
    return True


def fix_all(live, lane):
    live.esc_to_idle()
    live.gui(seed_fix_memory)
    live.select("Loose1")
    live.open_tool("FoamCAD_RepairFixAll")
    tol, dev = (str((live.field(k) or {}).get("value")) for k in ("tolerance", "max_deviation"))
    lane.note("Fix All reopened with a remembered tolerance 1.01 mm: tolerance=%r max_deviation=%r" % (tol, dev))
    lane.check(L.Live.shows(tol, "0.01 mm") or L.Live.shows(tol, "0.01"),
               "BUG-3032: Fix All never opens with a remembered tolerance above its maximum deviation",
               "tolerance=%r max_deviation=%r" % (tol, dev))
    # typed over the maximum: refused beside the field, nothing applied, the form stays open
    before = live.undo() or 0
    live.set_field("tolerance", "1.01 mm", then="Return")
    time.sleep(1.0)
    reason = live.gui(note("tolerance"))
    lane.check(bool(reason) and "maximum deviation" in reason and (live.undo() or 0) == before
               and live.active().get("options_tool"),
               "BUG-3032 (D9): a tolerance above the maximum deviation is refused beside the field, 0 undo",
               "reason=%r undo %s->%s tool=%s" % (reason, before, live.undo(), live.active().get("options_tool")))
    live.shot("bug3032-refused")
    # a valid pair commits one undo step
    live.set_field("tolerance", "0.01 mm", then="Tab")
    live.set_field("name", "Fixed_A", then="Tab", group="Advanced")
    lane.check((live.undo() or 0) == before and live.active().get("options_tool"),
               "D9: Tab on an Advanced field accepts the value only (0 undo, form open)",
               "undo %s->%s" % (before, live.undo()))
    objects = live.gui(names)
    live.commit("Done")
    after = wait_undo(live, before + 1, seconds=60)
    made = [n for n in live.gui(names) if n not in objects]
    labels = live.gui(lambda doc: [doc.getObject(n).Label for n in made])
    lane.check(after == before + 1 and "Fixed_A" in labels,
               "BUG-3032: Fix All on loose faces commits one undo step, named from its Advanced name",
               "undo %s->%s made=%s labels=%s" % (before, after, made, labels))
    live.shot("bug3032-committed")
    live.esc_to_idle()


# ---- D9 cells on the new Advanced fields
def small_faces_invalid(live, lane):
    live.esc_to_idle()
    live.select("Box")
    live.open_tool("FoamCAD_PrepRemoveSmall")
    before = live.undo() or 0
    live.set_field("faces", "0, x", then="Return", group="Advanced", verify=False)
    time.sleep(1.0)
    reason = live.gui(note("faces"))
    lane.check(bool(reason) and (live.undo() or 0) == before and live.active().get("options_tool"),
               "D9: Small Faces 'faces' = '0, x' is refused beside the field with 0 undo",
               "reason=%r undo %s->%s" % (reason, before, live.undo()))
    live.shot("d9-faces-refused")
    presses = live.esc_to_idle()
    lane.check(presses == 1 and (live.undo() or 0) == before, "D9: Esc closes Small Faces in one press, 0 undo",
               "presses=%s undo %s->%s" % (presses, before, live.undo()))


def stitch_click_away(live, lane):
    live.esc_to_idle()
    live.select("Loose2")
    live.open_tool("FoamCAD_PrepSew")
    before, objects = live.undo() or 0, live.gui(names)
    live.set_field("name", "Stitched_A", then="Tab", group="Advanced")
    # the host commits on a click away only for a changed number (a name or a choice alone is a setting for the
    # next value: options_host.has_pending_value), so a numeric Advanced key is the value here
    live.set_field("max_deviation", "0.5 mm", then="Tab", group="Advanced")
    view = live.ui().get("view") or {}
    live.ptr(action="click", point=[(view.get("width") or 800) // 2, 30], wait_ms=1500)
    after = wait_undo(live, before + 1, seconds=60)
    made = [n for n in live.gui(names) if n not in objects]
    labels = live.gui(lambda doc: [doc.getObject(n).Label for n in made])
    lane.check(after == before + 1 and "Stitched_A" in labels,
               "D9: a click on empty canvas commits Stitch with its Advanced max_deviation and name (1 undo)",
               "undo %s->%s made=%s labels=%s" % (before, after, made, labels))
    live.esc_to_idle()


# ---- T350: Bulk Rename commits on ticked regions
def checklist_texts(_doc):
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    view = FoamGui.getMainWindow().findChild(QtWidgets.QListWidget, "FoamCADBulkRenameRegions")
    if view is None:
        return None
    return [(view.item(i).text(), view.item(i).checkState() == QtCore.Qt.Checked) for i in range(view.count())]


def bulk_rename(live, lane):
    live.esc_to_idle()
    live.select()
    live.open_tool("FoamCAD_BulkRename")
    rows = live.gui(checklist_texts) or []
    lane.note("Bulk Rename rows: %s" % rows)
    picked = [text for text, _on in rows if "Inlet" in text][:1] or [t for t, _ in rows][:1]
    for text in picked:
        clicked = live.ptr(action="click", widget="FoamCADBulkRenameRegions", item=text, wait_ms=400)
        pressed = live.keys("Space", wait_ms=300)
        lane.note("click: %s; Space: %s" % (str(clicked)[:300], str(pressed)[:300]))
    ticked = [t for t, on in (live.gui(checklist_texts) or []) if on]
    lane.check(bool(ticked), "T350: a region is ticked in Bulk Rename by click and Space", str(ticked))
    chose = choose(live, "operation", "number_sequentially", "Number sequentially")  # M7: words, not the key
    lane.check(chose, "T350: number_sequentially chosen", str((live.field("operation") or {}).get("value")))
    live.set_field("start", "5", then="Tab", group="Advanced")
    before = live.undo() or 0
    live.commit("Done")
    after = wait_undo(live, before + 1)
    lane.check(after == before + 1, "T350: Bulk Rename Done renames the ticked region in one undo step",
               "undo %s->%s ticked=%s" % (before, after, ticked))
    rows_after = live.gui(lambda doc: [o.Label for o in doc.Objects])
    lane.note("objects after Bulk Rename: %s" % rows_after)
    live.shot("t350-bulk-rename")
    live.esc_to_idle()


# ---- T360: Check References commits on a moved reference
def move_ref(doc):
    import FoamApp
    import Part
    obj = doc.getObject("Ref")
    obj.Shape = Part.makeBox(10, 10, 10, FoamApp.Vector(505, 0, 0))
    doc.recompute()
    return True


def check_references(live, lane):
    live.esc_to_idle()
    live.gui(move_ref)
    live.select()
    live.open_tool("FoamCAD_CheckReferences")
    time.sleep(2.0)
    before = live.undo() or 0
    lane.note("Check References panel: %s" % [(f.get("field") or f.get("label"), f.get("value"))
                                              for f in live.panel().get("fields") or [] if f.get("visible")][:30])
    live.commit("Done")
    after = wait_undo(live, before + 1, seconds=30)
    # PLAN-038: a moved face keeps its name by itself, and Done then has nothing to do
    rows = [str(row) for f in live.panel().get("fields") or [] if isinstance(f.get("value"), list)
            for row in f["value"]]
    followed = bool(rows) and all("| SAME |" in row for row in rows if row.startswith("RefTop"))
    lane.check(after == before + 1 or followed and after == before,
               "T360: Check References Done refreshes the moved reference in one undo step, or it already followed",
               "undo %s->%s %s" % (before, after, rows))
    live.shot("t360-check-references")
    live.esc_to_idle()


def fixtures(live, lane):
    live.feature("Box", lambda P, V: P.makeBox(20, 20, 10))
    live.feature("Plate", lambda P, V: P.makePlane(20, 20, V(0, 0, 50)))
    live.feature("Plate2", lambda P, V: P.makePlane(20, 20, V(20, 0, 50)))
    live.feature("Rect", rect)
    live.feature("L1", lambda P, V: P.makeLine(V(0, 40, 0), V(10, 40, 0)))
    live.feature("L2", lambda P, V: P.makeLine(V(15, 45, 0), V(25, 45, 0)))
    live.feature("OpenBox", open_box)
    live.feature("Duct", lambda P, V: P.makeBox(40, 10, 10, V(300, 0, 0)))
    live.feature("Loose1", loose(400))
    live.feature("Loose2", loose(450))
    live.feature("Ref", lambda P, V: P.makeBox(10, 10, 10, V(500, 0, 0)))
    for name, role, members in (("Inlet", "inlet", ["Duct.Face1"]), ("Outlet", "outlet", ["Duct.Face2"]),
                                ("Walls", "wall", ["Duct.Face%d" % i for i in (3, 4, 5, 6)]),
                                ("RefTop", "wall", ["Ref.Face6"])):
        ok, reply = live.ex("SEM.SURFACE.CREATE", name=name, role=role, members=members)
        lane.note("fixture region %s: %s" % (name, ok if ok else str(reply)[:200]))
    ok, reply = live.ex("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"])
    lane.note("fixture volume Air: %s" % (ok if ok else str(reply)[:200]))


def retries(live, lane):
    seen = live.__dict__.get("retries") or []
    lane.note("input retries: %d %s" % (len(seen), seen[:10]))


def scenario(live, lane):
    fixtures(live, lane)
    keys_cases(live, lane)
    retries(live, lane)


UNITS = {"mm", "deg", "rad", "m", "cm", "in", "mm^2"}


def unplain(value):
    """A recorded parameter back as the facade takes it ([value, unit] -> Quantity)."""
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool)                 and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


def regions(doc):
    """{stable id: name} of the document's named regions."""
    import FoamApp
    FoamApp.setActiveDocument(doc.Name)
    from Gui import panel_regions
    return {row["sem_id"]: row["display_name"] for row in panel_regions.region_rows()}


def remap(value, swap):
    """*value* with every region id and document prefix of the GUI document replaced by the replay's."""
    if isinstance(value, str):
        for old, new in swap.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [remap(v, swap) for v in value]
    if isinstance(value, dict):
        return {remap(k, swap): remap(v, swap) for k, v in value.items()}
    return value


#: Operations the MCP route refuses (a person decides them); a GUI commit of one is not replayable.
HUMAN_ONLY = ("SEMANTIC.REFERENCES.REPAIR",)


def route_diff(live, lane, recorder, start, moved_at, gui_regions):
    """Replay every GUI commit of the behaviour run through MCP on the same fixtures in a fresh document and compare
    the two documents object by object (harness/route_diff); *gui_regions* are named before any rename."""
    import json
    import os
    from harness import route_diff as rd
    commits = recorder.commits(start)
    lane.note("GUI commits to replay: %s" % [(c["seq"], c["command_id"]) for c in commits])
    gui_cap = L.on_gui(lambda: rd.capture_document(live.doc()))
    gui_doc = live.made["document"]
    live.esc_to_idle()
    live.c.tool("session_detach")
    made, err = live.c.tool("document_create", name="P24R", pid=os.getpid())
    if not lane.check(not err, "route_diff: a second document for the MCP replay", str(made)[:200]):
        return
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made
    fixtures(live, lane)
    # the regions of the replay have their own stable ids, and members name their document: map both
    by_name = {name: sem_id for sem_id, name in live.gui(regions).items()}
    swap = {old: by_name[name] for old, name in gui_regions.items() if name in by_name}
    swap[gui_doc + "#"] = made["document"] + "#"
    lane.note("route_diff: region ids mapped %s" % swap)
    replies = []
    for c in commits:
        if moved_at is not None and c["seq"] >= moved_at and not replies.count("moved"):
            live.gui(move_ref)
            replies.append("moved")
        ok, reply = live.ex(c["command_id"], **{k: unplain(remap(v, swap)) for k, v in c["params"].items()})
        replies.append((c["command_id"], ok, None if ok else json.dumps(reply, default=str)[:1500]))
    lane.note("MCP replay: %s" % replies)
    mcp_cap = L.on_gui(lambda: rd.capture_document(live.doc()))
    result = rd.compare(gui_cap, mcp_cap)
    summary = rd.summary(result)
    (live.folder / "route_diff.json").write_text(json.dumps({"summary": summary, "diff": result,
                                                             "replies": replies}, indent=1, default=str),
                                                 encoding="utf-8")
    # SEMANTIC.REFERENCES.REPAIR is a human decision the MCP route refuses by design (12.15), so it is replayed
    # only to see that refusal; the documents must still agree
    human = [r for r in replies if r != "moved" and not r[1] and r[0] in HUMAN_ONLY and "UNSUPPORTED_OPERATION" in r[2]]
    lane.note("route_diff: refused on the MCP route by design: %s" % [r[0] for r in human])
    lane.check(bool(commits) and all(r == "moved" or r[1] or r in human for r in replies) and summary.endswith("PASS"),
               "route_diff: GUI and MCP give the same document for %d commits" % len(commits), summary)


def behaviour(live, lane):
    """BUG-3030, BUG-3032, T350, T360, the D9 cells, then GUI vs MCP for every commit made."""
    from harness import panel_fields
    fixtures(live, lane)
    named = live.gui(regions)  # the fixture regions, before Bulk Rename renames one
    recorder = panel_fields.Recorder().install()
    start, moved = recorder.mark(), [None]
    try:
        offset_curve(live, lane)
        fix_all(live, lane)
        small_faces_invalid(live, lane)
        stitch_click_away(live, lane)
        bulk_rename(live, lane)
        moved[0] = recorder.mark()
        check_references(live, lane)
    finally:
        recorder.uninstall()
    retries(live, lane)
    route_diff(live, lane, recorder, start, moved[0], named)

