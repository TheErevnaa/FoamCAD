# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G live proof: Export (BUG-2741), Split Line (BUG-2742/2968, P24-W0E-002), Rib (BUG-2743),
Insert Feature and Fix Feature (23A A-L1L6-004, A4-structure2) and Combine (23A A4-structure re-run).

Every case runs the tool through the GUI with the MCP input tools in one document, records the facade command the
GUI built (harness/panel_fields.Recorder), replays that command over MCP (session_execute) in a second document with
the same fixture, and compares the two documents with harness/route_diff.

The native file dialog of File > Export cannot be driven by the input tools (23A A4-file): the dialog's answer is
handed to the command with ``commands_export.inject_path`` (the same hook 23A used); everything after the dialog
(format choice, option values, the facade call) is the real command.
Run: python <gui_slot.py> <token> --runtime c --script Test/p24_lane_g_p24_gui_check.py --json <out>
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402

import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
UNITS = {"mm", "cm", "m", "in", "ft", "deg", "rad", "um", "km"}
DIFFS = {}


def unplain(value):
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool) \
                and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


def use_doc(live, tag):
    """A new live document in this window, attached and active (fixtures and the tool act on it)."""
    made, err = live.c.tool("document_create", name=tag, pid=os.getpid())
    assert not err, made
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made

    def activate(doc):
        import FoamGui
        App.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        FoamGui.Selection.clearSelection()
        return doc.Name
    live.gui(activate)
    return made["document"]


def sketch(live, name, z, rect):
    """A closed rectangle sketch in the plane z (fixture, built the same way in both documents)."""
    def build(doc):
        import Part
        import Sketcher  # noqa: F401
        s = doc.addObject("Sketcher::SketchObject", name)
        s.Placement = App.Placement(App.Vector(0, 0, z), App.Rotation())
        x0, y0, x1, y1 = rect
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            s.addGeometry(Part.LineSegment(App.Vector(a[0], a[1], 0), App.Vector(b[0], b[1], 0)))
        doc.recompute()
        return s.Name
    return live.gui(build)


def settle(live, seconds=30):
    """Wait (no key press) until the options panel has closed: a commit that runs as a job closes it when done."""
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not live.active().get("options_tool"):
            return True
        time.sleep(0.5)
    return False


def wait_for(test, seconds=30):
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.5)
    return False


def close_dialogs(live, presses=4):
    """Esc until ui_state lists no open dialog (an open modal blocks on_gui, so never read the model before)."""
    for _ in range(presses):
        if wait_for(lambda: not live.ui().get("dialogs"), 5):
            return True
        # Esc reaches the dialog when the focus is in it; else the dialog's own Cancel button (P24-W1G: an item
        # click on a modal's button can hit a deleted button of an earlier dialog, INTERNAL_FAILURE)
        live.keys("Escape", wait_ms=500)
        if wait_for(lambda: not live.ui().get("dialogs"), 3):
            return True
        live.ptr(action="click", item="Cancel", wait_ms=500)
    return not live.ui().get("dialogs")


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def history_len(live):
    return len(live.c.tool("workflow_state")[0].get("history", []))


def commits(mark, op):
    return [c for c in RECORDER.commits(mark) if c["command_id"] == op]


def diff_case(live, lane, label, fixture, gui_action, op, *, ignore=()):
    """GUI document: fixture, then gui_action; MCP document: fixture, then the GUI's command over MCP; compare."""
    use_doc(live, "G" + label)
    fixture(live)
    u0, mark = undo_count(live), RECORDER.mark()
    gui_action(live)
    settle(live)
    live.esc_to_idle()
    sent = commits(mark, op)
    u1 = undo_count(live)
    gui_cap = live.gui(lambda doc: route_diff.capture_document(doc, undo_steps=u1 - u0))
    lane.note("%s: GUI sent %s; undo %d -> %d" % (label, [c["params"] for c in sent], u0, u1))
    if not lane.check(len(sent) >= 1, "%s: the GUI committed %s" % (label, op)):
        return None, gui_cap
    use_doc(live, "M" + label)
    fixture(live)
    h0 = history_len(live)
    ok, reply = live.ex(op, **unplain(sent[-1]["params"]))
    lane.check(ok, "%s: the same %s over MCP commits" % (label, op), "" if ok else str(reply)[:300])
    h1 = history_len(live)
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc, history_steps=h1 - h0))
    result = route_diff.compare(gui_cap, mcp_cap, ignore=ignore)
    DIFFS[label] = {"command_id": op, "sent": sent[-1]["params"], "summary": route_diff.summary(result),
                    "diff": result}
    lane.check(result["verdict"] == "PASS", "%s: route_diff GUI vs MCP" % label, route_diff.summary(result))
    return result, gui_cap


def box(name, size=20, at=(0, 0, 0)):
    def make(live):
        mm = live.mm
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size), width=mm(size), height=mm(size),
                position=[mm(at[0]), mm(at[1]), mm(at[2])])
    return make


def faces_of(gui_cap, name):
    rec = (gui_cap or {}).get("objects", {})
    shaped = [r for n, r in rec.items() if r.get("shape") and r.get("visible") and n != name]
    return [r["shape"].get("faces") for r in shaped]


# --------------------------------------------------------------------------------------------- cases

def split_line(live, lane):
    def fixture(live):
        box("Box")(live)
        sketch(live, "Rect", 25, (5, 5, 15, 15))

    def gui_face_pick(live):
        live.tree_select("Rect")
        live.select("Rect", "Box.Face6")  # the 3D face pick (fixture set-up of the selection, BUG-2968)
        live.open_tool("FoamCAD_SplitLine")
        panel = live.panel()
        mode, faces = live.field("mode", panel), live.field("faces", panel)
        lane.note("Split Line panel: mode=%s faces=%s" % (mode, faces))
        lane.check(mode is not None and "project" in str(mode.get("value")).lower(),
                   "Split Line opens on the MCP default method (project)", mode)
        lane.check(faces is not None and "Box.Face6" in json.dumps(faces.get("value")),
                   "the 3D face pick fills 'Only these faces' with Box.Face6", faces)
        live.shot("splitline-facepick")
        live.commit("Done", wait_ms=3000)

    result, cap = diff_case(live, lane, "SplitFacePick", fixture, gui_face_pick, "CAD.SPLIT_LINE")
    lane.check(7 in faces_of(cap, "Box"), "the face-picked split line splits the top face (7 faces)", faces_of(cap, "Box"))

    def gui_loop(live):
        live.select("Box", "Rect")
        live.open_tool("FoamCAD_SplitLine")
        live.commit("Done", wait_ms=3000)

    result, cap = diff_case(live, lane, "SplitClosedLoop", fixture, gui_loop, "CAD.SPLIT_LINE")
    lane.check(7 in faces_of(cap, "Box"), "a closed sketch inside the face splits it (P24-W0E-002, 7 faces)",
               faces_of(cap, "Box"))

    # D9 contract on the panel: Esc closes in one press with no undo step
    use_doc(live, "GSplitEsc")
    fixture(live)
    u0 = undo_count(live)
    live.select("Box", "Rect")
    live.open_tool("FoamCAD_SplitLine")
    opened = bool(live.panel().get("fields"))
    live.keys("Escape", wait_ms=800)
    t = live.active()
    lane.check(opened and not t.get("options_tool") and undo_count(live) == u0,
               "Split Line: Esc closes the panel in one press with 0 undo steps", t)


def rib(live, lane):
    def fixture(live):
        box("Box")(live)
        mm = live.mm
        live.ex("CAD.CURVE.CREATE", kind="polyline", name="RibPath",
                points=[[mm(0), mm(10), mm(30)], [mm(10), mm(10), mm(25)], [mm(20), mm(10), mm(30)]])

    def gui(live):
        live.select("Box", "RibPath")
        live.open_tool("FoamCAD_Rib")
        live.set_field("thickness", "2 mm")
        live.shot("rib-panel")
        live.commit("Done", wait_ms=3000)

    result, cap = diff_case(live, lane, "RibPolyline", fixture, gui, "CAD.RIB")
    vols = [r["shape"].get("volume") for r in (cap or {}).get("objects", {}).values()
            if r.get("shape") and r.get("visible") and r["shape"].get("solids")]
    lane.check(any(v and v > 8000 + 1 for v in vols), "the rib on a polyline adds a web to the box", vols)


def export(live, lane):
    folder = Path(tempfile.mkdtemp(prefix="p24g-export-"))
    for ext in ("stl", "obj", "ply", "3mf", "gltf"):
        use_doc(live, "GExport" + ext.upper())
        box("Box")(live)
        path = folder / ("gui." + ext)

        def inject(doc, path=path):
            for mod in ("Gui.commands_export", "commands_export"):
                if mod in sys.modules:
                    sys.modules[mod].inject_path(str(path))
            return True
        live.gui(inject)
        live.tree_select("Box")
        mark = RECORDER.mark()
        live.open_tool("FoamCAD_Export", wait_ms=3000)
        wait_for(lambda: path.exists() and path.stat().st_size > 0)  # the export runs as a job
        live.esc_to_idle()
        sent = [c for c in RECORDER.commits(mark) if c["command_id"].startswith("DOC.EXPORT.")]
        lane.note("Export .%s: GUI sent %s" % (ext, [(c["command_id"], c["params"]) for c in sent]))
        if not lane.check(path.exists() and path.stat().st_size > 0, "plain Export to .%s writes the file (BUG-2741)"
                          % ext, "sent %s" % [c["command_id"] for c in sent]):
            continue
        params = unplain(sent[-1]["params"])
        mpath = folder / ("mcp." + ext)
        params["path"] = str(mpath)
        ok, reply = live.ex(sent[-1]["command_id"], **params)
        wait_for(lambda: mpath.exists() and mpath.stat().st_size > 0)
        lane.check(ok and mpath.exists(), ".%s: the same export over MCP writes the file" % ext, str(reply)[:200])

        def facets(doc, a=str(path), b=str(mpath)):
            import Mesh
            try:
                return Mesh.Mesh(a).CountFacets, Mesh.Mesh(b).CountFacets
            except Exception as exc:  # noqa: BLE001 - a format the Mesh reader does not read
                return repr(exc), None
        if ext != "gltf":
            got = live.gui(facets)
            DIFFS["Export_" + ext] = {"sent": sent[-1]["params"], "facets_gui_mcp": got}
            lane.check(got[1] is not None and got[0] == got[1], ".%s: GUI and MCP files have the same facets" % ext,
                       got)
        else:
            sizes = (path.stat().st_size, mpath.stat().st_size if mpath.exists() else None)
            DIFFS["Export_gltf"] = {"sent": sent[-1]["params"], "bytes_gui_mcp": sizes}
            lane.check(sizes[0] == sizes[1], ".gltf: GUI and MCP files have the same size", sizes)


def insert_feature(live, lane):
    def fixture(live):
        box("IBox")(live)

    dialog = "FoamCADInsertAtBar"

    def fields():
        v = live.c.tool("ui_state", panel=dialog)[0]
        p = v.get("panel") or v
        return {f.get("objectName"): f for f in p.get("fields") or []}

    def type_params(text):
        live.c.tool("input_keys", widget="FoamCADInsert_params", keys=["Ctrl+A"])
        live.typ(text, widget="FoamCADInsert_params", wait_ms=200)

    def gui(live):
        u0 = undo_count(live)
        live.open_tool("FoamCAD_InsertAtBar", wait_ms=1500)
        f = fields()
        if not lane.check("FoamCADInsert_params" in f, "the Insert dialog opens", list(f)[:12]):
            return
        bad = '{"edges": [1], "distance": "2 mm"'  # JSON without its closing brace
        type_params(bad)
        live.ptr(action="click", widget=dialog, item="OK", wait_ms=800)
        f = fields()
        # ui_state lists no QLabel: the reason label is read with input_probe (and seen in the screenshot)
        reason = (live.c.tool("input_probe", widget="FoamCADInsert_reason")[0].get("widget") or {})
        live.shot("insert-bad-json")
        lane.note("reason label: %s" % reason)
        lane.check(bool(f) and "not valid JSON" in str(reason.get("text")),
                   "a bad line is refused with the reason beside the field; the dialog stays open", reason)
        lane.check(bad in str((f.get("FoamCADInsert_params") or {}).get("value")), "the typed text is kept",
                   f.get("FoamCADInsert_params"))
        type_params('{"edges": [1], "distance": "2 mm"}')
        live.ptr(action="click", widget=dialog, item="OK", wait_ms=3000)
        lane.check(not fields().get("FoamCADInsert_params"), "a good JSON line closes the dialog")
        live.esc_to_idle()
        lane.check(undo_count(live) == u0 + 1, "Insert commits one undo step (no empty step for the refused try)",
                   "%d -> %d" % (u0, undo_count(live)))

    diff_case(live, lane, "InsertJSON", fixture, gui, "CAD.HISTORY.INSERT")


def fix_feature(live, lane):
    use_doc(live, "GFix")
    box("FBox")(live)
    ok, reply = live.ex("CAD.CHAMFER", base="FBox", edges=[1], distance=live.mm(1), name="Chamfer")
    lane.check(ok, "fixture: a healthy chamfer", str(reply)[:200])
    u0 = live.undo()
    live.select("Chamfer")  # Fix Feature is active with exactly one feature selected
    live.open_tool("FoamCAD_FixFeature", wait_ms=1500)
    st = live.c.tool("ui_state")[0]
    text = json.dumps(st, default=str)
    live.shot("fix-healthy")
    lane.check("rebuilds without an error" in text, "Fix Feature words a healthy feature truthfully")
    lane.check("Chamfer: failed" not in text, "Fix Feature does not call a healthy feature failed")
    if not lane.check(close_dialogs(live), "Esc (or Cancel) closes the Fix Feature dialog"):
        return  # a modal still open blocks every GUI-thread read after this
    live.esc_to_idle()
    lane.check(live.undo() == u0, "cancelling Fix Feature adds no undo step", "%s -> %s" % (u0, live.undo()))


def combine(live, lane):
    def fixture(live):
        box("A")(live)
        box("B", at=(10, 10, 0))(live)

    def gui(live):
        live.tree_select("A", "B")
        live.open_tool("FoamCAD_DirectCombineMerge")
        if live.panel().get("fields"):
            live.commit("Done", wait_ms=3000)

    diff_case(live, lane, "Combine", fixture, gui, "DIRECT.COMBINE.MERGE")


def scenario(live, lane):
    L.on_gui(RECORDER.install)
    try:
        for case in (split_line, rib, export, insert_feature, combine, fix_feature):
            try:
                case(live, lane)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                lane.check(False, "%s ran to its end" % case.__name__, "%s: %s" % (type(exc).__name__, exc))
                live.esc_to_idle()
    finally:
        L.on_gui(RECORDER.uninstall)
        (live.folder / "route_diff.json").write_text(json.dumps(DIFFS, indent=1, default=str), encoding="utf-8")
        for label, d in DIFFS.items():
            lane.note("[DIFF] %s %s" % (label, d.get("summary") or d.get("facets_gui_mcp") or d.get("bytes_gui_mcp")))


L.run(scenario, "p24_lane_g_p24_gui_check", timeout=850)
