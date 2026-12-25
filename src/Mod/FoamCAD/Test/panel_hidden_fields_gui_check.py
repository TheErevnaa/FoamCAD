# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 guard G3 (live): what a tool panel sends is what it shows (BUG-4745, 4752, 4786, 4787 and siblings).

Run with ``Distribution/gui_evidence.py --script Test/panel_hidden_fields_gui_check.py``.

Every tool in ``TOOLS`` is opened by its command on a fixture. Its choice and tick fields are switched (each alone,
and each together with the choices that hide fields). In every such state each field of the form is given another
value and the request the panel would send is built again by the panel's own preview callback; the facade is not run:

* a hidden field that changes the request, or refuses it, is a FAIL: the user cannot see it nor put it back;
* a visible field that never changes the request in a state is printed as [INFO] "no effect", a hint only.

A tool that opens no form with a preview is a FAIL too, so the guard cannot pass by testing nothing.
"""
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

V = App.Vector
LIMIT_S = 25.0  # per tool; a cut run says so
failed = []

#: (command, picks). A pick is an object name or (name, "face test"/sub-element).
TOP, HOLE, ROUND = "top", "hole", "round"
TOOLS = (
    ("FoamCAD_Hole", [("Block", TOP)]),
    ("FoamCAD_Shell", [("Block", TOP)]),
    ("FoamCAD_Chamfer", [("Base", "Edge1")]),
    ("FoamCAD_Fillet", [("Base", "Edge1")]),
    ("FoamCAD_Mirror", ["Block"]),
    ("FoamCAD_PatternLinear", ["Base"]),
    ("FoamCAD_PatternCircular", ["Base"]),
    ("FoamCAD_Pad", ["Profile"]),
    ("FoamCAD_Pocket", ["Base", "Cut"]),
    ("FoamCAD_Revolve", ["Profile"]),
    ("FoamCAD_CreateDatum", [("Block", TOP)]),
    ("FoamCAD_Pull", [("Block", TOP)]),
    ("FoamCAD_MoveFace", [("Block", TOP)]),
    ("FoamCAD_MoveFace", [("Block", HOLE)]),
    ("FoamCAD_EnclosureBox", ["Block"]),
    ("FoamCAD_RotatingRegion", ["Block"]),
    ("FoamCAD_RefinementVolume", ["Block"]),
    ("FoamCAD_OversetRegion", ["Block"]),
    ("FoamCAD_DirectReplaceFace", [("Block", TOP)]),
    ("FoamCAD_DirectPullUpTo", [("Block", TOP)]),
    ("FoamCAD_DirectCombineMerge", ["Base", "Tool"]),
    ("FoamCAD_DirectFillLoopPatch", ["Open"]),
    ("FoamCAD_DirectMoveBody", ["Block"]),
    ("FoamCAD_DirectPullSweep", [("Base", TOP), "Path"]),
    ("FoamCAD_DirectPullRevolve", [("Base", TOP)]),
    ("FoamCAD_Draft", [("Base", "Face1")]),
    ("FoamCAD_LinkLinearArray", ["Base"]),
    ("FoamCAD_LinkCircularArray", ["Base"]),
    ("FoamCAD_EnclosureSphere", ["Block"]),
    ("FoamCAD_EnclosureCustom", ["Block"]),
    ("FoamCAD_Scale", ["Base"]),
    ("FoamCAD_SplitLine", ["Base"]),
    ("FoamCAD_SurfaceProfile", ["Path"]),
    ("FoamCAD_SurfaceThicken", ["Sheet"]),
    ("FoamCAD_SurfaceTrim", ["Sheet", "Tool"]),
    ("FoamCAD_SymmetryCut", ["Base"]),
    ("FoamCAD_PeriodicSector", ["Base"]),
    ("FoamCAD_Midsurface", ["Base"]),
    ("FoamCAD_PrepAuto", ["Block"]),
)


#: (command, field): why a hidden field may differ in the request.
ALLOWED = {
    ("FoamCAD_Pull", "component_name"): "read only for Result New component, which shows it",
    ("FoamCAD_RefinementVolume", "margin"): "with Uniform off the margins per face replace it",
    ("FoamCAD_EnclosureBox", "top"): "a cylinder takes no top clearance; the facade does not read it",
    ("FoamCAD_EnclosureBox", "bottom"): "a cylinder takes no bottom clearance; the facade does not read it",

    ("FoamCAD_Fillet", "radius_rows"): "filled by the table drawn above the fields",
    ("FoamCAD_Fillet", "stations"): "filled by the table drawn above the fields",
    ("FoamCAD_SurfaceThicken", "reverse"): "switched by the arrow button of the panel",
    ("FoamCAD_PrepAuto", "protect_regions"): "filled by the checklist of the panel",
}


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def fixture(doc):
    import Part

    def add(name, shape):
        doc.addObject("Part::Feature", name).Shape = shape

    box = Part.makeBox(40, 40, 10)
    upright = [e for e in box.Edges if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1]
    add("Block", box.makeFillet(2.0, upright).cut(Part.makeCylinder(3, 12, V(20, 20, -1))).removeSplitter())
    add("Base", Part.makeBox(20, 20, 10, V(100, 0, 0)))
    add("Tool", Part.makeBox(5, 5, 5, V(105, 5, 7)))
    shell = Part.makeBox(20, 20, 10, V(200, 0, 0))
    add("Open", Part.makeShell([f for f in shell.Faces if abs(f.CenterOfMass.z - 10) > 1e-6]))
    add("Path", Part.makePolygon([V(110, 10, 10), V(110, 10, 40)]))
    add("Sheet", Part.makePlane(30, 30, V(300, 0, 0)))
    sketch = doc.addObject("Sketcher::SketchObject", "Profile")
    points = [V(400, 0, 0), V(420, 0, 0), V(420, 10, 0), V(400, 10, 0)]
    for a, b in zip(points, points[1:] + points[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))
    cut = doc.addObject("Sketcher::SketchObject", "Cut")
    cut.Placement.Base = V(105, 5, 10)
    points = [V(0, 0, 0), V(8, 0, 0), V(8, 8, 0), V(0, 8, 0)]
    for a, b in zip(points, points[1:] + points[:1]):
        cut.addGeometry(Part.LineSegment(a, b))
    doc.recompute()


def sub_of(doc, name, what):
    faces = doc.getObject(name).Shape.Faces
    if what == TOP:
        return "Face%d" % (max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.z) + 1)
    if what == HOLE:
        return next("Face%d" % i for i, f in enumerate(faces, 1)
                    if "Cylinder" in type(f.Surface).__name__ and abs(f.Surface.Radius - 3) < 1e-6)
    return what


def held(function, name):
    """What *name* is in the closure of *function* (the form's own callback, not a copy of it)."""
    return function.__closure__[function.__code__.co_freevars.index(name)].cell_contents


def others(field, value):
    """Other values of *field* a user could have left in it."""
    if field.kind == "bool":
        return [not value]
    if field.kind == "choice":
        return [c for c in field.choices if c != value]
    if field.kind == "int":
        return [value + 1]
    if field.kind in ("length", "angle", "number"):
        if hasattr(value, "unit"):
            return [type(value)(value.value + 1.37, value.unit)]
        return [value + 1.37]
    if field.kind == "text":
        return ["7", "M8x1.0" if "size" in field.name or "thread" in field.name else "Zz"]
    if field.kind == "pick":
        if isinstance(value, tuple) and len(value) == 3 and all(isinstance(c, float) for c in value):
            return [(value[0] + 1.37, value[1], value[2])]
        return ["Tool.Face1"] if isinstance(value, str) else [("Tool.Face1",), ()]
    return []


class Probe:
    def __init__(self, dock):
        from Gui import preview as preview_module
        self.dock, self.module = dock, preview_module
        self.build = held(dock._foamcad_preview, "preview")
        self.fields = held(dock._foamcad_fields_on_screen, "fields")
        self.sent = []

    def request(self, values):
        """The request the panel builds from *values*, as text; a refusal is its words."""
        from foamcad.facade import CommandResult, LifecycleState
        self.sent = []
        real = self.module.show
        self.module.show = lambda op, params: (self.sent.append((op, params)),
                                               CommandResult(LifecycleState.PLANNED, op, message=""))[1]
        try:
            self.build(values)
        except Exception as exc:  # noqa: BLE001 - the words the panel shows
            return "refused: %s" % exc
        finally:
            self.module.show = real
        return repr([(op, sorted(params.items())) for op, params in self.sent]) if self.sent else "nothing"

    def set(self, field, value):
        widget = self.dock._foamcad_fields[field.name][0]
        if field.kind == "bool":
            widget.setChecked(value)
        else:
            widget.setCurrentIndex(widget.findText(value))

    def shown(self):
        return self.dock._foamcad_fields_on_screen()


def probe(tool, dock):
    """({hidden field: first state it is sent in}, {visible field: states without effect}, states, cut short)"""
    form = Probe(dock)
    for toggle, _content, _names in dock._foamcad_groups.values():
        toggle.setChecked(True)
    drivers = [f for f in form.fields if f.kind in ("choice", "bool")
               and form.dock._foamcad_fields[f.name][0].isEnabled()]
    start = {f.name: dock._foamcad_values()[f.name] for f in drivers}
    leaks, idle, states, end = {}, {}, 0, time.monotonic() + LIMIT_S
    first = form.shown()
    hiding = []  # the options that change what is shown

    def back():
        for f in drivers:
            if dock._foamcad_values()[f.name] != start[f.name]:
                form.set(f, start[f.name])

    def look(label):
        nonlocal states
        states += 1
        if states % 4 == 0:  # the window answers, or the hang watchdog writes a dump; no preview runs
            timer = getattr(dock, "_foamcad_preview_timer", None)
            if timer is not None:
                timer.stop()
            QtWidgets.QApplication.processEvents()
        values, shown = dock._foamcad_values(), form.shown()
        base = form.request(dict(values))
        for f in form.fields:
            changed = any(form.request(dict(values, **{f.name: other})) != base
                          for other in others(f, values[f.name]))
            if changed and f.name not in shown:
                leaks.setdefault(f.name, "%s: %s" % (label, base[:160]))
            elif not changed and f.name in shown and not base.startswith("refused"):
                idle.setdefault(f.name, label)

    def options(f):
        return [not start[f.name]] if f.kind == "bool" else [
            c for c in f.choices if c != start[f.name]][:14]

    look("as opened")
    for f in drivers:
        for value in options(f):
            form.set(f, value)
            if dock._foamcad_values()[f.name] == value:
                if form.shown() != first:
                    hiding.append((f, value))
                look("%s=%s" % (f.name, value))
            back()
            if time.monotonic() > end:
                return leaks, idle, states, True
    for f, value in hiding:
        for g in drivers:
            if g is f:
                continue
            for other in options(g):
                form.set(f, value)
                form.set(g, other)
                got = dock._foamcad_values()
                if got[f.name] == value and got[g.name] == other and g.name in form.shown():
                    look("%s=%s, %s=%s" % (f.name, value, g.name, other))
                back()
                if time.monotonic() > end:
                    return leaks, idle, states, True
    return leaks, idle, states, False


def run():
    window = Gui.getMainWindow()
    Gui.activateWorkbench("FoamCADModel")
    doc = App.newDocument("G3Panels")
    fixture(doc)
    from Gui.history_observer import install
    install().reconcile(doc, "G3 fixtures")
    Gui.SendMsgToActiveView("ViewFit")
    settle(300)
    try:
        for command, picks in TOOLS:
            Gui.Selection.clearSelection()
            for pick in picks:
                name, sub = (pick, "") if isinstance(pick, str) else pick
                Gui.Selection.addSelection(doc.Name, name, sub_of(doc, name, sub) if sub else "")
            settle()
            label = "%s on %s" % (command[8:], ", ".join(p if isinstance(p, str) else ".".join(p) for p in picks))
            Gui.runCommand(command, 0)
            settle(300)
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            if dock is None or not dock.isVisible() or getattr(dock, "_foamcad_preview", None) is None:
                check(False, "%s: opens a form with a preview" % label)
                if dock is not None and dock.isVisible():
                    dock._foamcad_close()
                    settle(100)
                continue
            try:
                leaks, idle, states, cut = probe(command, dock)
                for name in [n for n in leaks if (command, n) in ALLOWED]:
                    print("[INFO] %s: hidden '%s' allowed: %s" % (label, name, ALLOWED[command, name]), flush=True)
                    del leaks[name]
                for name, where in leaks.items():
                    print("[INFO] %s: hidden '%s' is sent (%s)" % (label, name, where), flush=True)
                if idle:
                    print("[INFO] %s: shown, no effect: %s" % (label, idle), flush=True)
                check(not leaks, "%s: no hidden field is sent (%d states%s): %s" % (
                    label, states, ", cut at the time limit" if cut else "", sorted(leaks)))
            except Exception as exc:  # noqa: BLE001 - the next tool still runs
                import traceback
                traceback.print_exc()
                check(False, "%s: probe raised %r" % (label, exc))
            try:
                dock._foamcad_close()
            except RuntimeError:
                pass
            settle(150)
        check(doc.UndoCount == 0, "the guard changed nothing in the document (undo %d)" % doc.UndoCount)
    finally:
        settle(200)
        App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
print("G3 PANEL HIDDEN FIELDS GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
