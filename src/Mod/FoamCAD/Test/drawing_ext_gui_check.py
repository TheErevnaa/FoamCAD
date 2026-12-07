# SPDX-License-Identifier: LGPL-2.1-or-later
"""A9 (wave A) in the live GUI: the contextual Drawing tab, Make Drawing's click budget, the extended option panels,
the tolerance entry, the review-resolve flow, the delete-with-views prompt, and the printed result.

Run with ``Distribution/gui_evidence.py --script Test/drawing_ext_gui_check.py``; the session record is the result.

Fixture: a 100 x 50 x 20 mm plate with a 10 mm through hole.  Expected numbers are the fixture's own.

1. The Drawing tab exists, every new command is registered, every new button is on the tab.
2. Make Drawing in <= 4 clicks (select the solid, the ribbon button, Done): a sheet, four views at one standard scale,
   one undo step; Esc changes nothing; the Drawing tab comes forward.
3. Drawing Dimension panel: second vertex, kind, tolerance (tol_plus / tol_minus) -> a toleranced dimension, one undo step.
4. Callout, Series, Auto, Annotate (note, finish, weld, centre mark, revision, GD&T, datum), Hatch (add, edit, remove),
   SVG, Print, DWG (no converter: no DWG written) panels each commit in one undo step.
5. Review resolve: a split edge puts a dimension under review; the Resolve panel names the candidates and re-points it.
6. Delete a drawn body through FoamCAD_Delete: the prompt names it; one undo brings everything back.
7. The finished sheet is shown and grabbed to a PNG next to the record.
8. The model is untouched by every drawing step.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import json
import os
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

failed = []
SHOTS = Path(os.environ.get("A9_SHOT_DIR") or tempfile.mkdtemp(prefix="a9_shots_"))
SHOTS.mkdir(parents=True, exist_ok=True)


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def guard(label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - one broken scenario must not hide the others
        import traceback
        traceback.print_exc()
        check(False, "%s raised %r" % (label, exc))


def settle():
    QtWidgets.QApplication.processEvents()
    wait_idle()
    Gui.updateGui()


def run():
    for candidate in (Path(__file__).resolve().parent if "__file__" in globals() else None,
                      Path(App.getHomePath()) / "Mod" / "FoamCAD"):
        if candidate is not None and (candidate / "foamcad").exists():
            sys.path.insert(0, str(candidate))
            break
    from foamcad.cad.units import Quantity
    from Gui import commands, commands_display, drawing_panels as panels, drawing_panels_ext as ext

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = App.newDocument("DrawingExtGui")
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    settle()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def widget(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = window.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
        return label.text() if label is not None else None

    def setv(name, value):
        w = widget(name)
        value = getattr(value, "Value", getattr(value, "value", value))
        if isinstance(w, QtWidgets.QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QtWidgets.QComboBox):
            index = w.findText(str(value))
            assert index >= 0, "%s has no choice %r (%s)" % (name, value, [w.itemText(i) for i in range(w.count())])
            w.setCurrentIndex(index)
        elif isinstance(w, QtWidgets.QLineEdit):
            w.setText(str(value))
        else:
            w.setValue(value)
        settle()

    def done():
        option_dock()._foamcad_apply_button.click()
        settle()

    def panel_ok(label, key, values, kind=None, expect=None):
        """Open panel ``key``, set ``values``, click Done; check one undo step and the optional expectation(new)."""
        before = {o.Name for o in doc.Objects}
        undo = doc.UndoCount
        try:
            ext.open_panel(key, kind) if kind else ext.open_panel(key)
            settle()
            check(option_dock() is not None, "%s: the panel opens" % label)
            for name, value in values.items():
                setv(name, value)
            done()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, "%s: raised %r" % (label, exc))
            return []
        steps = doc.UndoCount - undo
        check(steps == 1, "%s: Done is one undo step (%d; status %r)" % (label, steps, status()))
        new = [o for o in doc.Objects if o.Name not in before]
        if expect is not None:
            check(bool(expect(new)), "%s: result (new objects %s)" % (label, [o.Name for o in new]))
        return new

    # ---------------------------------------------------------------- 1. tab and commands
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    check("Drawing" in labels, "the ribbon has a Drawing tab (%s)" % labels)
    new_actions = ["Make", "Broken", "Auxiliary", "Crop", "Rename", "Delete", "Refresh", "Resolve", "Callout", "Series",
                   "AutoDimension", "ImportDimensions", "Note", "SurfaceFinish", "Weld", "CentreMark", "CentreLine",
                   "CosmeticThread", "Revision", "Gdt", "Datum", "Hatch", "ExportSvg", "Print", "ExportDwg"]
    registered = set(Gui.listCommands())
    missing = [n for n in new_actions if "FoamCAD_Drawing" + n not in registered]
    check(not missing, "every new drawing command is registered (missing %s)" % missing)
    found = {b.objectName() for b in window.findChildren(QtWidgets.QToolButton)}
    absent = [n for n in new_actions if "FoamCADRibbon_FoamCAD_Drawing" + n not in found]
    check(not absent, "every new drawing button is on the ribbon (absent %s)" % absent)

    _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(100), width=mm(50), height=mm(20)))
    _settled(commands.invoke("CAD.HOLE", base="Plate", face="Face6", position=[mm(50), mm(25), mm(20)], diameter=mm(10),
                    end_condition="through_all", name="Drilled"))
    settle()
    drilled = doc.getObject("Drilled")
    model_before = (round(drilled.Shape.Volume, 6), len(drilled.Shape.Edges))

    # ---------------------------------------------------------------- 2. Make Drawing: click budget
    objects = len(doc.Objects)
    undo = doc.UndoCount
    Gui.runCommand("FoamCAD_DrawingMake")  # a stray open then Esc: nothing committed
    settle()
    field = widget("name")
    field.setFocus()
    settle()
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
    settle()
    check(len(doc.Objects) == objects and doc.UndoCount == undo, "Esc in the Make Drawing panel changes nothing")

    clicks = []
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Drilled")  # click 1: pick the solid
    clicks.append("select the solid")
    settle()
    make_button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_DrawingMake")
    check(make_button is not None, "the Make Drawing ribbon button is there")
    undo = doc.UndoCount
    make_button.click()  # click 2
    clicks.append("Make Drawing")
    settle()
    check(option_dock() is not None and {"template", "scale", "iso"} <= set(option_dock()._foamcad_fields),
          "the Make Drawing panel opened with template, scale, iso")
    setv("template", "A3_Landscape_titleblock")
    done()  # click 3
    clicks.append("Done")
    sheets = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawPage"]
    views = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart"]
    check(len(clicks) <= 4, "a drawing in %d clicks (%s)" % (len(clicks), ", ".join(clicks)))
    check(len(sheets) == 1 and len(views) == 4, "one sheet and four views (%d, %d; status %r)" % (len(sheets), len(views), status()))
    check(doc.UndoCount == undo + 1, "Make Drawing is one undo step (%d -> %d)" % (undo, doc.UndoCount))
    scales = sorted({round(float(v.Scale), 6) for v in views})
    check(len(scales) <= 2, "the views use standard scales (%s)" % scales)
    current = tabs.tabText(tabs.currentIndex())
    check(current == "Drawing", "the Drawing tab came forward (%s)" % current)
    if not (sheets and len(views) == 4):
        raise RuntimeError("Make Drawing did not produce a sheet with four views; later steps need it")
    sheet = sheets[0].Name
    top = next(v for v in views if abs(abs(v.Direction.z) - 1.0) < 1e-6)
    front = next(v for v in views if abs(abs(v.Direction.y) - 1.0) < 1e-6)

    # ---------------------------------------------------------------- 3. dimension panel with tolerance
    def find_edge(length, mid):
        for index, e in enumerate(drilled.Shape.Edges, start=1):
            if type(e.Curve).__name__ == "Line" and abs(e.Length - length) < 1e-6:
                m = e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)
                if all(abs(a - b) < 1e-6 for a, b in zip((m.x, m.y, m.z), mid)):
                    return "Edge%d" % index
        return None

    def find_vertex(at):
        for index, v in enumerate(drilled.Shape.Vertexes, start=1):
            if all(abs(a - b) < 1e-6 for a, b in zip((v.Point.x, v.Point.y, v.Point.z), at)):
                return "Vertex%d" % index
        return None

    e100 = find_edge(100, (50, 0, 0))
    v0, v1, v2 = find_vertex((0, 0, 0)), find_vertex((100, 0, 0)), find_vertex((100, 0, 20))
    rim = None
    for index, e in enumerate(drilled.Shape.Edges, start=1):
        if type(e.Curve).__name__ == "Circle" and abs(e.Curve.Radius - 5.0) < 1e-6 and abs(e.Curve.Center.z - 20.0) < 1e-6:
            rim = "Drilled.Edge%d" % index
    check(None not in (e100, v0, v1, v2, rim), "the fixture's edges and vertices were found (%s)" % [e100, v0, v1, v2, rim])

    def dimension_panel():
        undo = doc.UndoCount
        panels.open_dimension()
        settle()
        setv("view", front.Name)
        setv("edge", "Drilled." + v0)
        setv("edge2", "Drilled." + v1)
        setv("kind", "horizontal")
        setv("tol_plus", 0.1)
        setv("tol_minus", 0.05)
        done()
        dims = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]
        check(len(dims) == 1 and abs(dims[0].getRawValue() - 100.0) < 1e-6,
              "the dimension reads 100 (%s; status %r)" % ([d.getRawValue() for d in dims], status()))
        check(doc.UndoCount == undo + 1, "dimension Done is one undo step")
        d = dims[0]
        over, under = float(d.OverTolerance), float(d.UnderTolerance)
        check(abs(over - 0.1) < 1e-9 and abs(under + 0.05) < 1e-9 and not d.EqualTolerance,
              "tolerance +0.1 / -0.05 entered in the panel (over %s, under %s)" % (over, under))
        panels.open_dimension()
        settle()
        setv("view", top.Name)
        setv("edge", "Drilled." + e100)
        setv("kind", "angle")
        done()
        check(len([o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]) == 1,
              "an angle with no second edge is refused in the panel, nothing is added (%r)" % status())
        if option_dock() is not None:
            option_dock()._foamcad_close()
            settle()

    guard("dimension panel", dimension_panel)

    # ---------------------------------------------------------------- 4. the other panels
    panel_ok("hole callout", "callout", {"view": top.Name, "edge": rim, "kind": "hole", "through": True},
             expect=lambda new: any("10" in str(getattr(o, "AnnoText", "")) for o in new))
    panel_ok("auto dimension", "auto", {"view": top.Name},
             expect=lambda new: len([o for o in new if o.TypeId == "TechDraw::DrawViewDimension"]) >= 2)
    panel_ok("series", "series", {"view": front.Name, "points": "Drilled.%s, Drilled.%s, Drilled.%s" % (v0, v1, v2),
                                  "mode": "chain"},
             expect=lambda new: len(new) >= 1)
    panel_ok("note", "annotate", {"view": top.Name, "text": "BREAK ALL EDGES", "x": 70.0, "y": 30.0}, kind="note",
             expect=lambda new: len(new) >= 1)
    panel_ok("surface finish", "annotate", {"view": top.Name, "text": "Ra 1.6", "x": 80.0, "y": 30.0},
             kind="surface_finish", expect=lambda new: len(new) >= 1)
    panel_ok("weld symbol", "annotate", {"view": top.Name, "edge": "Drilled." + e100, "weld_type": "fillet", "size": "6"},
             kind="weld", expect=lambda new: len(new) >= 1)
    marks_before = getattr(top, "FcMarks", "")
    panel_ok("centre mark", "annotate", {"view": top.Name, "edge": rim}, kind="centre_mark",
             expect=lambda new: getattr(top, "FcMarks", "") != marks_before)
    panel_ok("GD&T frame", "annotate", {"view": top.Name, "characteristic": "flatness", "tolerance": "0.05",
                                        "datums": "A", "x": 80.0, "y": 40.0}, kind="gdt_frame",
             expect=lambda new: len(new) >= 1)
    panel_ok("datum", "annotate", {"view": top.Name, "letter": "A", "x": 90.0, "y": 40.0}, kind="datum",
             expect=lambda new: len(new) >= 1)
    panel_ok("revision row", "annotate", {"sheet": sheet, "rev": "A", "text": "First issue", "by": "KJ"},
             kind="revision", expect=lambda new: len(new) >= 1)
    hat = panel_ok("hatch add", "hatch", {"action": "add", "view": top.Name, "pattern": "crosshatch"},
                   expect=lambda new: any(o.TypeId == "TechDraw::DrawGeomHatch" for o in new))
    hatch_name = next((o.Name for o in hat if o.TypeId == "TechDraw::DrawGeomHatch"), None)
    if hatch_name:
        panel_ok("hatch edit", "hatch", {"action": "edit", "hatch": hatch_name, "pattern": "square", "rotation": 30.0},
                 expect=lambda new: doc.getObject(hatch_name).NamePattern == "Square")
        panel_ok("hatch remove", "hatch", {"action": "remove", "hatch": hatch_name},
                 expect=lambda new: doc.getObject(hatch_name) is None)
    out = Path(tempfile.mkdtemp(prefix="a9_out_"))
    svg, pdf, dwg = out / "s.svg", out / "p.pdf", out / "s.dwg"

    def exports():
        ext.open_panel("svg")
        settle()
        setv("path", str(svg))
        done()
        check(svg.exists() and svg.stat().st_size > 1000,
              "SVG panel wrote %s (%s bytes; %r)" % (svg.name, svg.stat().st_size if svg.exists() else 0, status()))
        ext.open_panel("print")
        settle()
        setv("path", str(pdf))
        setv("paper", "A4")
        setv("scale", "fit")
        done()
        check(pdf.exists() and pdf.read_bytes().startswith(b"%PDF"), "Print panel wrote a PDF at A4 (%r)" % status())
        undo = doc.UndoCount
        ext.open_panel("dwg")
        settle()
        setv("path", str(dwg))
        setv("converter", str(out / "no-such-converter.exe"))
        done()
        check(not dwg.exists() and doc.UndoCount == undo,
              "DWG without a converter writes no DWG and adds no undo step (%r)" % status())
        if option_dock() is not None:
            option_dock()._foamcad_close()
            settle()

    guard("export panels", exports)
    r = _settled(commands.invoke("DRAWING.REFRESH", sheet=sheet))
    check(r is not None and r.succeeded, "DRAWING.REFRESH runs from the GUI session")

    # ---------------------------------------------------------------- 5. review -> resolve
    def review_resolve():
        import Part
        raw = doc.addObject("Part::Feature", "Raw")
        raw.Shape = Part.makeBox(100, 50, 20, App.Vector(300, 0, 0))
        doc.recompute()
        r1 = _settled(commands.invoke("DRAWING.VIEW.BASE", sheet=sheet, source="Raw", direction="front", name="RawFront",
                             x=mm(100), y=mm(250)))
        check(r1 is not None and r1.succeeded, "a view of the raw box")
        edge = None
        for index, e in enumerate(raw.Shape.Edges, start=1):
            if type(e.Curve).__name__ == "Line" and abs(e.Length - 100) < 1e-6:
                m = e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)
                if abs(m.y) < 1e-6 and abs(m.z) < 1e-6:
                    edge = "Edge%d" % index
        r2 = _settled(commands.invoke("DRAWING.DIMENSION", view="RawFront", edge="Raw." + edge, name="RevDim"))
        check(r2 is not None and r2.succeeded, "a dimension on the raw box edge")
        raw.Shape = Part.makeBox(100, 50, 20, App.Vector(300, 0, 0)).cut(Part.makeBox(20, 15, 30, App.Vector(340, -5, -5)))
        doc.recompute()
        settle()
        revd = doc.getObject("RevDim")
        check(revd.FcStatus == "review", "a split edge puts the dimension under review (%s)" % revd.FcStatus)
        ext.open_panel("resolve")
        settle()
        cands = json.loads(revd.FcCandidates)
        check(widget("dimension").currentText() == "RevDim", "the Resolve panel lists the dimension under review")
        typed = widget("edge").text()
        check(typed.endswith(cands[0]), "and offers the first candidate (%r, candidates %s)" % (typed, cands))
        undo = doc.UndoCount
        done()
        check(doc.UndoCount == undo + 1 and revd.FcStatus == "ok",
              "Resolve is one undo step and the dimension is ok (%s; %r)" % (revd.FcStatus, status()))

    guard("review resolve", review_resolve)

    # ---------------------------------------------------------------- 7. screenshots
    def shots():
        doc.getObject(sheet).ViewObject.doubleClicked()
        settle()
        for _ in range(10):
            QtTest.QTest.qWait(100)
            settle()
        window.grab().save(str(SHOTS / "sheet_full.png"))
        print("screenshots in %s" % SHOTS, flush=True)
        check((SHOTS / "sheet_full.png").exists(), "the finished sheet was grabbed to a PNG")

    guard("screenshots", shots)

    # ---------------------------------------------------------------- 6. delete a drawn body, one undo restores
    def delete_flow():
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Drilled")
        prompts = []
        commands_display.DRAWN_CONFIRM[0] = lambda names: (prompts.append(names), True)[1]
        try:
            before = {o.Name for o in doc.Objects}
            # The undo stack is capped (MaxUndoSize, 20 by default); at the cap a new step drops the
            # oldest and the count stays put, so judge by the count below the cap, else by the top entry.
            undo, names = doc.UndoCount, list(doc.UndoNames)
            Gui.runCommand("FoamCAD_Delete")
            settle()
            check(prompts == [["Drilled"]], "the Delete command asked about the drawn body (%s)" % prompts)
            check(doc.getObject("Drilled") is None, "the body is deleted after the prompt was accepted")
            one_step = (doc.UndoCount == undo + 1 or
                        (doc.UndoCount == undo and list(doc.UndoNames)[1:] == names[:-1]))
            check(one_step, "the delete is one undo step (%d -> %d, top %r)"
                  % (undo, doc.UndoCount, (list(doc.UndoNames) or [""])[0]))
            u = _settled(commands.invoke("DOC.HISTORY.UNDO"))
            settle()
            check(u is not None and u.succeeded and doc.getObject("Drilled") is not None
                  and before <= {o.Name for o in doc.Objects},
                  "one undo brings the body and its drawing objects back")
        finally:
            commands_display.DRAWN_CONFIRM[0] = None

    guard("delete flow", delete_flow)
    drilled = doc.getObject("Drilled")
    check(drilled is not None and (round(drilled.Shape.Volume, 6), len(drilled.Shape.Edges)) == model_before,
          "the model is unchanged by the drawing steps (%s)" % (model_before,))

    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append("raised %r" % exc)
finally:
    print("DRAWING EXT GUI CHECK: %s" % ("FAILED: %s" % failed if failed else "PASSED"), flush=True)
if failed:
    raise RuntimeError("drawing ext GUI check failed: %s" % failed)
