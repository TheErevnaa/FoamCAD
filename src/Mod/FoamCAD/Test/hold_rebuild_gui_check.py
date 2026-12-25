# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-083, Hold Rebuild over several sketch edits.

Closing a native Sketcher edit recomputes the whole document, so editing each
section of a loft rebuilt the loft (and everything downstream) once per
section. Sketch tab > Sketch > Edit Sketch drop-down > Hold Rebuild holds the
rebuild: each section's edit closes with only that sketch recomputed, the
status bar says the rebuild is held, and clicking Hold Rebuild again rebuilds
the model once. Hold Rebuild clicked while a sketch is open leaves the sketch
first. Undo stays per sketch edit.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.8):  # > the ribbon's 350 ms state timer
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def hold_rebuild():
        """What a user clicks: the Hold Rebuild entry under Edit Sketch."""
        action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_HoldRebuild")
        check("ribbon entry Hold Rebuild is there and enabled",
              action is not None and action.isEnabled())
        if action is not None:
            action.trigger()
        settle()
        return action

    counts = {}
    # BUG-3037: since PLAN-019 P7-NAT the release rebuilds once as DOC.RECOMPUTE in the pool, whose result is applied
    # to the document; this document's slotRecomputedObject does not see that rebuild, so the rebuilds are counted
    # where they are asked for
    from Gui import commands_rebuild
    rebuilds = []
    scheduled = commands_rebuild.recompute_scheduled

    def counted(doc_, *args, **kwargs):
        rebuilds.append(doc_.Name)
        return scheduled(doc_, *args, **kwargs)
    commands_rebuild.recompute_scheduled = counted

    class Counter:
        def slotRecomputedObject(self, obj):  # noqa: N802 - FoamCAD API
            counts[obj.Name] = counts.get(obj.Name, 0) + 1

    def edit_section(sketch, chord, wait=True):
        """Open the sketch, swap its square for a two-edge lens, close it."""
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle()
        doc.openTransaction("Edit section")  # as a Sketcher tool records its edit
        sketch.delGeometries(list(range(len(sketch.Geometry))))
        h = chord / 2
        sketch.addGeometry([Part.LineSegment(FoamApp.Vector(-h, 0, 0), FoamApp.Vector(h, 0, 0)),
                            Part.ArcOfCircle(FoamApp.Vector(h, 0, 0), FoamApp.Vector(0, chord * 0.2, 0),
                                             FoamApp.Vector(-h, 0, 0))], False)
        doc.commitTransaction()
        settle(0.3)
        FoamGui.runCommand("Sketcher_LeaveSketch")  # the Sketcher's Close
        if wait:
            settle()

    mm = lambda x, y: [Quantity(float(x), "mm"), Quantity(float(y), "mm")]  # noqa: E731

    def build(label):
        """A loft over three square sections in a new document."""
        made = FoamApp.newDocument(label)
        FoamApp.setActiveDocument(made.Name)
        FoamGui.setActiveDocument(made.Name)
        settle()
        squares = []
        for z in (0, 20, 40):
            created = run("CAD.SKETCH.CREATE", plane="XY", name=f"Sec{z}",
                          position=[Quantity(0.0, "mm"), Quantity(0.0, "mm"), Quantity(float(z), "mm")])
            name = created.created[0].identifier
            square = [(-5, -2), (5, -2), (5, 2), (-5, 2)]
            for a, b in zip(square, square[1:] + square[:1]):
                run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=mm(*a), end=mm(*b))
            squares.append(made.getObject(name))
        solid = made.getObject(run("CAD.LOFT", sections=[s.Name for s in squares], solid=True,
                                   name="Blade").created[0].identifier)
        settle()
        return made, squares, solid

    def rebuilt(label):
        """The loft follows the edited sections: two side faces and two ends, and nothing is left to do."""
        wait_idle()
        settle(0.5)
        blade = doc.getObject("Blade")
        states = {o.Name: list(o.State) for o in (*(doc.getObject("Sec%d" % z) for z in (0, 20, 40)), blade)}
        check("BUG-5010: %s: the loft has its new shape (%d faces, %s)" % (label, len(blade.Shape.Faces), states),
              len(blade.Shape.Faces) == 4 and all(s == ["Up-to-date"] for s in states.values()))

    doc = None
    observer = Counter()
    try:
        doc, sections, loft = build("HoldRebuild")
        FoamApp.addDocumentObserver(observer)

        faces_before = len(loft.Shape.Faces)
        hold_rebuild()
        check("Hold Rebuild sets the document's Skip recomputes flag", doc.RecomputesFrozen is True)
        status = window.statusBar().currentMessage()
        check("the status bar says the rebuild is held (%r)" % status, status.startswith("Rebuild held"))
        for sketch in sections[:2]:
            edit_section(sketch, 10)
        check("closing two section edits rebuilt no loft (%s)" % counts.get(loft.Name, 0),
              counts.get(loft.Name, 0) == 0)
        check("each closed section shows its new two-edge wire (%s)"
              % [len(s.Shape.Edges) for s in sections[:2]],
              all(len(s.Shape.Edges) == 2 for s in sections[:2]))
        check("the loft keeps its old shape while held (%d faces)" % len(loft.Shape.Faces),
              len(loft.Shape.Faces) == faces_before)

        # The last section: release while its edit is still open.
        FoamGui.ActiveDocument.setEdit(sections[2].Name)
        settle()
        doc.openTransaction("Edit section")
        sections[2].delGeometries(list(range(len(sections[2].Geometry))))
        sections[2].addGeometry([Part.LineSegment(FoamApp.Vector(-5, 0, 0), FoamApp.Vector(5, 0, 0)),
                                 Part.ArcOfCircle(FoamApp.Vector(5, 0, 0), FoamApp.Vector(0, 2, 0),
                                                  FoamApp.Vector(-5, 0, 0))], False)
        doc.commitTransaction()
        settle(0.3)
        undo_before = list(doc.UndoNames)
        start = time.perf_counter()
        hold_rebuild()
        in_edit = FoamGui.ActiveDocument.getInEdit()
        check("releasing with a sketch open leaves the sketch (%s)" % in_edit, in_edit is None)
        check("the release clears the flag", doc.RecomputesFrozen is False)
        wait_idle()
        settle(0.3)
        check("the release rebuilt the loft once (%d rebuild(s) asked, %d recomputed here)"
              % (rebuilds.count(doc.Name), counts.get(loft.Name, 0)),
              rebuilds.count(doc.Name) == 1 and counts.get(loft.Name, 0) <= 1)
        check("the loft is valid with the new sections (faces %d, State %s)"
              % (len(loft.Shape.Faces), list(loft.State)),
              loft.Shape.isValid() and not ({"Touched", "Invalid"} & set(loft.State))
              and len(loft.Shape.Faces) == 4)
        status = window.statusBar().currentMessage()
        check("the status bar reports the one rebuild (%r)" % status, status.startswith("Rebuilt "))
        print("release took %.2f s; undo stack %s -> %s"
              % (time.perf_counter() - start, undo_before[:4], doc.UndoNames[:4]), flush=True)
        names = list(doc.UndoNames)
        check("each held sketch edit is still its own undo step (%s)" % names[:6],
              names.count("Edit section") == 3)
        for _ in range(names.index("Edit section") + 1):
            doc.undo()
        settle()
        check("undo after the release steps back the last sketch edit only (geometries %s)"
              % [len(s.Geometry) for s in sections],
              [len(s.Geometry) for s in sections] == [2, 2, 4])
        FoamApp.closeDocument(doc.Name)

        # BUG-5010: Recompute pressed at once after a section edited while held was closed
        from Gui import native_tasks
        doc, sections, loft = build("HoldRecompute")
        commands_rebuild.hold(doc)
        for sketch in sections[:2]:
            edit_section(sketch, 10)
        edit_section(sections[2], 10, wait=False)
        native_tasks.run_command("Std_Refresh")
        rebuilt("Recompute right after an edit made while held")
        commands_rebuild.release(doc)
        rebuilt("released after that Recompute")
        FoamApp.closeDocument(doc.Name)

        # BUG-5010: edited while held, saved, reopened: the sections still count as edited
        folder = tempfile.mkdtemp()
        doc, sections, loft = build("HoldSaved")
        path = str(Path(folder) / "HoldSaved.FCStd")
        doc.saveAs(path)
        settle()
        commands_rebuild.hold(doc)
        for sketch in sections:
            edit_section(sketch, 10)
        doc.save()
        settle()
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        settle(1.5)
        native_tasks.run_command("Std_Refresh")
        rebuilt("saved while held, reopened, Recompute")

        # BUG-5010: the reopened file is held, one section made twice as long and the hold released at once
        commands_rebuild.hold(doc)
        edit_section(doc.getObject("Sec0"), 20, wait=False)
        commands_rebuild.release(doc)
        rebuilt("reopened, held, edited, released at once")
        ends = sorted(round(v.Point.x, 3) for v in doc.getObject("Blade").Shape.Vertexes if abs(v.Point.z) < 1e-6)
        check("BUG-5010: the loft starts at the longer section (x %s)" % ends, ends == [-10.0, 10.0])
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        commands_rebuild.recompute_scheduled = scheduled
        try:
            FoamApp.removeDocumentObserver(observer)
        except Exception:  # noqa: BLE001 - never added
            pass
        try:
            if doc is not None and FoamApp.getDocument(doc.Name):
                doc.RecomputesFrozen = False
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("HOLD REBUILD GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "hold_rebuild_gui_check"):
    sys.exit(main())
