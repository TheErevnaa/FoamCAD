# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: solid-feature panels after D4 (parity completion wave D).

Each tool is opened from its own ribbon command on real selections, the options are set in the
Options card, the tool is committed, and the model is measured against a closed form:

  * R1-B5: Pad of faces picked on a sketch's region surface pads just those regions;
  * R1-B9/B10: Revolve defaults to the sketch's own centre line (auto) and grooves with Cut;
  * R1-B12/m53: Sweep twist in turns, and a helix pitch that needs no picked path;
  * R1-B22: Fillet of a Body feature's edges is a PartDesign::Fillet in the Body;
  * R1-B17/m52: the Hole panel stages its fields by type and a tapped hole records its thread;
  * R1-m60: Intersect keeps the regions ticked in the Combine panel.

Screenshots of the panels go to FOAMCAD_SOLID_D4_OUT.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import importlib.util
import math
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import commands as base
    from Gui.commands import invoke, session
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_SOLID_D4_OUT") or (
        Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-solid_d4_gui_check"))))
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def mm(v):
        return Quantity(float(v), "mm")

    def settle():
        for _ in range(20):
            app.processEvents()

    def close(a, b, rel=1e-6):
        return abs(a - b) <= rel * max(1.0, abs(b))

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture " + name)
        return doc

    def select(doc, *items):
        FoamGui.Selection.clearSelection()
        for item in items:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
        settle()

    def sketch(name, w, h, **where):
        return _settled(invoke("CAD.SKETCH.CONSTRAIN", name=name, width=mm(w), height=mm(h), plane="XY",
                      **where)).created[0].identifier

    def open_tool(command):
        FoamGui.runCommand(command, 0)
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        ok = dock is not None and dock.isVisible()
        check("%s opens the Options card" % command, ok)
        if ok and dock._foamcad_preview_timer is not None:
            dock._foamcad_preview_timer.stop()
        if ok:
            for group in getattr(dock, "_foamcad_groups", {}).values() or ():
                try:
                    (group[0] if isinstance(group, tuple) else group).setChecked(True)
                except Exception:  # noqa: BLE001
                    pass
            settle()
        return dock if ok else None

    def set_field(dock, name, value):
        widget = dock._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentIndex(widget.findText(str(value)))
        elif isinstance(widget, QtWidgets.QLineEdit):
            widget.setText(str(value))
        else:
            widget.setValue(value)
        dock._foamcad_preview_timer.stop()
        settle()

    def shown(dock, name):
        widget = dock._foamcad_fields[name][0]
        row = widget.parentWidget()
        return not widget.isHidden() and not (row is not None and row is not dock and row.isHidden())

    def shot(dock, name):
        FoamGui.updateGui()
        settle()
        check("saved " + name, dock.grab().save(str(output / name)))

    def commit(dock, label):
        result = resolve(dock._foamcad_apply())
        ok = result is not None and (result.succeeded or result.needs_review)
        check("%s commits (%s)" % (label, getattr(result, "message", None)), ok)
        settle()
        return result if ok else None

    def close_dock(dock):
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        settle()

    def bodies(doc):
        return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]

    def newest_body(doc, known):
        fresh = [b for b in bodies(doc) if b.Name not in known]
        return fresh[-1] if fresh else None

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    docs = []

    def loop(sk, pts):
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            sk.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)))

    try:
        # ---- 1. R1-B5: Pad of a picked sketch region
        doc = new_doc("D4Regions")
        docs.append(doc)
        made = _settled(invoke("CAD.SKETCH.CREATE", name="Nest", plane="XY"))
        nest = doc.getObject(made.created[0].identifier)
        loop(nest, [(-10, -10), (10, -10), (10, 10), (-10, 10)])
        loop(nest, [(-4, -4), (4, -4), (4, 4), (-4, 4)])
        doc.recompute()
        invoke("CAD.SKETCH.REGION.SYNC", source=nest.Name)
        surface = doc.getObject("Nest_Surface")
        check("the sketch has a region surface with two faces", surface is not None and len(surface.Shape.Faces) == 2)
        if surface is not None:
            ring = next(i + 1 for i, f in enumerate(surface.Shape.Faces) if close(f.Area, 336))
            select(doc, "Nest_Surface.Face%d" % ring)
            dock = open_tool("FoamCAD_Pad")
            if dock is not None:
                check("the Pad card says which regions it pads",
                      any("region" in w.text().lower() for w in dock.findChildren(QtWidgets.QLabel)))
                set_field(dock, "length", 5.0)
                shot(dock, "d4-pad-region.png")
                r = commit(dock, "Pad of the picked ring region")
                if r is not None:
                    body = next(iter(bodies(doc)), None)
                    check("only the ring is padded: V %.3f = 1680" % body.Shape.Volume, close(body.Shape.Volume, 336 * 5))
                close_dock(dock)

        # ---- 2. R1-B9 / B10: Revolve about the sketch's own centre line, then a groove
        doc = new_doc("D4Revolve")
        docs.append(doc)
        made = _settled(invoke("CAD.SKETCH.CREATE", name="RevSk", plane="XZ"))
        rsk = doc.getObject(made.created[0].identifier)
        loop(rsk, [(10, 0), (20, 0), (20, 10), (10, 10)])
        rsk.addGeometry(Part.LineSegment(FoamApp.Vector(5, -5, 0), FoamApp.Vector(5, 15, 0)), True)
        doc.recompute()
        select(doc, rsk.Name)
        dock = open_tool("FoamCAD_Revolve")
        if dock is not None:
            combo = dock._foamcad_fields["axis"][0]
            items = [combo.itemText(i) for i in range(combo.count())]
            check("Axis offers auto and defaults to it for a sketch with a centre line (%s)" % combo.currentText(),
                  "auto" in items and combo.currentText() == "auto")
            ops = dock._foamcad_fields["operation"][0]
            check("Operation offers Add and Cut (%s)" % [ops.itemText(i) for i in range(ops.count())],
                  ops.count() == 2 and ops.currentText().startswith("Add"))
            shot(dock, "d4-revolve-auto.png")
            r = commit(dock, "Revolve about the centre line")
            if r is not None:
                body = next(iter(bodies(doc)), None)
                want = math.pi * (15 ** 2 - 5 ** 2) * 10
                check("ring about the centre line x=5: V %.3f = %.3f" % (body.Shape.Volume, want),
                      close(body.Shape.Volume, want, 1e-5))
            close_dock(dock)
            body = next(iter(bodies(doc)), None)
            made = _settled(invoke("CAD.SKETCH.CREATE", name="GrooveSk", plane="XZ"))
            gsk = doc.getObject(made.created[0].identifier)
            loop(gsk, [(17, 4), (23, 4), (23, 6), (17, 6)])
            gsk.addGeometry(Part.LineSegment(FoamApp.Vector(5, -5, 0), FoamApp.Vector(5, 15, 0)), True)
            doc.recompute()
            if body is not None:
                select(doc, body.Name, gsk.Name)
                dock = open_tool("FoamCAD_Revolve")
                if dock is not None:
                    ops = dock._foamcad_fields["operation"][0]
                    check("with a solid picked the Operation defaults to Cut (%s)" % ops.currentText(),
                          ops.currentText().startswith("Cut"))
                    combo = dock._foamcad_fields["axis"][0]
                    check("the groove sketch's own centre line is the default axis (%s)" % combo.currentText(),
                          combo.currentText() == "auto")
                    before = body.Shape.Volume
                    r = commit(dock, "groove Revolve")
                    if r is not None:
                        want = before - math.pi * (15 ** 2 - 12 ** 2) * 2
                        check("groove removes the overlap: V %.3f = %.3f" % (body.Shape.Volume, want),
                              close(body.Shape.Volume, want, 1e-5))
                    close_dock(dock)

        # ---- 3. R1-B12 / m53: Sweep twist by turns, and a helix without a picked path
        doc = new_doc("D4Sweep")
        docs.append(doc)
        spine = invoke("CAD.CURVE.CREATE", kind="polyline", name="Spine",
                       points=[(mm(0), mm(0), mm(0)), (mm(0), mm(0), mm(40))]).created[0].identifier
        prof = sketch("TProf", 10, 4)
        select(doc, prof, spine)
        dock = open_tool("FoamCAD_Sweep")
        if dock is not None:
            names = set(dock._foamcad_fields)
            check("Sweep lists Twist (turns) and the Helix fields",
                  {"twist_turns", "helix_pitch", "helix_turns", "helix_axis", "helix_left"} <= names)
            check("the helix fields are hidden until a pitch is given", not shown(dock, "helix_turns"))
            set_field(dock, "twist_turns", 2.0)
            r = commit(dock, "Sweep twisted two turns")
            if r is not None:
                obj = next((o for o in doc.Objects if o.Name.startswith("Sweep")), None)
                check("a twisted prism keeps its section area: V %.3f = 1600" % obj.Shape.Volume,
                      obj is not None and close(obj.Shape.Volume, 1600, 5e-3))
            close_dock(dock)
        made = _settled(invoke("CAD.SKETCH.CONSTRAIN", name="Tooth", width=mm(2), height=mm(2), plane="XZ",
                      position=(mm(10), mm(0), mm(0))))
        tooth = made.created[0].identifier
        select(doc, tooth)
        dock = open_tool("FoamCAD_Sweep")
        if dock is not None:
            set_field(dock, "helix_pitch", 6.0)
            check("a pitch shows the turns, axis and hand fields",
                  shown(dock, "helix_turns") and shown(dock, "helix_axis") and shown(dock, "helix_left"))
            set_field(dock, "helix_turns", 3.0)
            shot(dock, "d4-sweep-helix.png")
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "helix Sweep with no path picked")
            if r is not None:
                fresh = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
                want = 4 * 2 * math.pi * 10 * 3
                check("thread volume %.3f = %.3f (Pappus)" % (fresh[-1].Shape.Volume if fresh else 0, want),
                      bool(fresh) and close(fresh[-1].Shape.Volume, want, 0.01))
            close_dock(dock)

        # ---- 4. R1-B22: Fillet of a Body feature's edges
        doc = new_doc("D4Fillet")
        docs.append(doc)
        fsk = sketch("FB", 20, 10)
        _settled(invoke("CAD.PAD", profile=fsk, length=mm(10), body=True, name="PadFB"))
        pad = doc.getObject("PadFB")
        top = [i + 1 for i, e in enumerate(pad.Shape.Edges) if close(e.BoundBox.ZMin, 10) and close(e.BoundBox.ZMax, 10)]
        select(doc, *["PadFB.Edge%d" % i for i in top])
        dock = open_tool("FoamCAD_Fillet")
        if dock is not None:
            set_field(dock, "radius", 1.0)
            r = commit(dock, "Fillet of the Body's top edges")
            if r is not None:
                fillet = next((o for o in doc.Objects if o.TypeId == "PartDesign::Fillet"), None)
                body = next(iter(bodies(doc)), None)
                check("a PartDesign::Fillet in the Body (%s)" % (fillet.TypeId if fillet else None),
                      fillet is not None and body is not None and fillet in body.Group)
                check("no Part::Fillet outside it", not [o for o in doc.Objects if o.TypeId == "Part::Fillet"])
                check("volume %.3f is below the box" % body.Shape.Volume, body.Shape.Volume < 2000 - 1)
            close_dock(dock)

        # ---- 5. R1-B17 / m52: the Hole panel stages by type; a tapped hole records its thread
        doc = new_doc("D4Hole")
        docs.append(doc)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(60), width=mm(40), height=mm(20),
               position=(mm(-30), mm(-20), mm(0))))
        block = doc.getObject("Block")
        top_face = next("Face%d" % i for i, f in enumerate(block.Shape.Faces, 1)
                        if close(f.CenterOfMass.z, 20) and f.Surface.Axis.z != 0)
        select(doc, "Block." + top_face)
        dock = open_tool("FoamCAD_Hole")
        if dock is not None:
            check("Simple: Diameter and the Standard group show; thread, slot and pipe fields do not",
                  shown(dock, "diameter") and shown(dock, "size") and not shown(dock, "thread")
                  and not shown(dock, "slot_length") and not shown(dock, "pipe_thread"))
            set_field(dock, "hole_type", "Counterbore")
            check("Counterbore adds its two fields and the screw-cut choice",
                  shown(dock, "cbore_diameter") and shown(dock, "cbore_depth") and shown(dock, "cut_type")
                  and not shown(dock, "modelled_thread"))
            set_field(dock, "hole_type", "Slot")
            check("Slot shows Slot length / angle and hides the Standard group",
                  shown(dock, "slot_length") and shown(dock, "slot_angle") and not shown(dock, "size")
                  and not shown(dock, "standard") and not shown(dock, "cut_type") and not shown(dock, "cbore_depth"))
            set_field(dock, "hole_type", "Pipe tap")
            check("Pipe tap hides Diameter (its thread sets the drill) and the Standard group",
                  shown(dock, "pipe_thread") and not shown(dock, "diameter") and not shown(dock, "size"))
            set_field(dock, "hole_type", "Tapped")
            check("Tapped shows Thread and Model the thread, not the screw-cut choice",
                  shown(dock, "thread") and shown(dock, "modelled_thread") and not shown(dock, "cut_type")
                  and not shown(dock, "pipe_thread"))
            shot(dock, "d4-hole-tapped.png")
            set_field(dock, "body", False)
            set_field(dock, "end_condition", "Blind")
            set_field(dock, "diameter", 5.0)
            set_field(dock, "depth", 12.0)
            set_field(dock, "thread", "M6")
            r = commit(dock, "tapped M6 hole")
            if r is not None:
                cut = next((o for o in doc.Objects if hasattr(o, "CosmeticThreads")), None)
                entries = list(getattr(cut, "CosmeticThreads", ())) if cut is not None else []
                check("the hole records its cosmetic thread for drawings (%s)" % entries,
                      len(entries) == 1 and "|M6|" in entries[0])
            close_dock(dock)

        # ---- 6. R1-m60: Intersect keeps the regions ticked in the Combine panel
        doc = new_doc("D4Intersect")
        docs.append(doc)
        for i, name in enumerate(("RA", "RB")):
            _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(20), width=mm(10), height=mm(10),
                   position=(mm(12 * i), mm(0), mm(0))))
        select(doc, "RA", "RB")
        dock = open_tool("FoamCAD_DirectCombineIntersect")
        if dock is not None:
            check("Intersect shows the three region switches",
                  all(shown(dock, k) for k in ("keep_overlap", "keep_first", "keep_second")))
            set_field(dock, "keep_first", True)
            set_field(dock, "refine", False)
            shot(dock, "d4-intersect-regions.png")
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "Intersect keeping overlap and first-only")
            if r is not None:
                fresh = sorted(round(o.Shape.Volume, 3) for o in doc.Objects
                               if o.Name not in known and getattr(o, "Shape", None) is not None and o.Shape.Solids)
                check("overlap 800 and first-only 1200 (%s)" % fresh, fresh == [800.0, 1200.0])
            close_dock(dock)
            select(doc, "RA", "RB")
            dock = open_tool("FoamCAD_DirectCombineIntersect")
            if dock is not None:
                set_field(dock, "operation", "Merge")
                check("Merge hides the region switches", not shown(dock, "keep_first"))
                close_dock(dock)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        prefs.SetBool("BackgroundPreview", background)
        options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if options is not None and getattr(options, "_foamcad_close", None):
            try:
                options._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("SOLID D4 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "solid_d4_gui_check"):
    sys.exit(main())
