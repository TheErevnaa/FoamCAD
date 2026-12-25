# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5054: a round, chamfer or shell keeps its edge when the length or the sketch under it is changed later.

A name in an element map holds numbers of strings. The same string got another number when it was used again, and
another one from a fresh worker process: the edge had a new name after an edit, the link was looked up by the old one,
and the round failed ("Missing edge link") although its edge was still there. Bodies made from sketches are hit (their
names go through the string table), boxes are not. Each model is made as a person makes it (the ribbon's Pad, Pull,
Combine and Fillet), its length is typed in Properties and its sketch dimension changed, then undo, redo, save, close,
open and edit again. Judged by geometry: the feature is valid, it names the edge that lies where the picked one lay,
and that edge is really gone from the result (the new surface lies within one radius of it).

In six parts (one window session holds 15 minutes): the ribbon's Pad and Pull; Combine, Loft and Chamfer; loose Part
features as MCP and scripts make them; two bodies and two documents edited in turn; one round after Combine, Shell and
a sketch on a face; two files saved by the published 1.1.6, one while all was right and one with two rounds lost:
these stay marked as lost, never on another edge and never in the way of an edit, until the person puts them back with
a double-click and OK, and hold from then on (fixtures/bug5054_right_1f.foamcad and bug5054_broken_1f.foamcad).

Run: python Distribution/gui_evidence.py --timeout 900 --script Test/bug5054_round_keeps_edge_gui_check.py
"""
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

import _qt_live
from job_wait import resolve as _settled

PART = globals().get("SHARD", 1)


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import job_host
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    count = {"PASS": 0, "FAIL": 0}

    def check(what, ok, detail=""):
        count["PASS" if ok else "FAIL"] += 1
        print("  [%s] %s: %s" % ("PASS" if ok else "FAIL", what, detail), flush=True)

    def settle(s):
        end = time.time() + s
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(fn, s):
        end = time.time() + s
        while time.time() < end and not fn():
            app.processEvents()
            time.sleep(0.05)
        return fn()

    def run(op, **p):
        r = _settled(invoke(op, **p))
        settle(0.8)
        if r is None or not r.succeeded:
            raise RuntimeError("%s: %s" % (op, getattr(r, "message", None)))
        return r

    # ------------------------------------------------------------- the picked edges, found by where they lie
    def along(e, axis):
        return type(e.Curve).__name__ == "Line" and abs(abs(getattr(e.tangentAt(e.FirstParameter), axis)) - 1) < 1e-6

    def best(shape, axis, key):
        found = [(tuple(round(v, 5) for v in key(e.CenterOfMass)), -i) for i, e in enumerate(shape.Edges, 1)
                 if along(e, axis)]
        return -max(found)[1] if found else None

    corner = lambda s: best(s, "z", lambda c: (c.x + c.y,))  # noqa: E731 - the upright edge at +x +y
    front = lambda s: best(s, "x", lambda c: (c.z, -c.y))  # noqa: E731 - the highest edge along x, nearest to -y

    back = lambda s: best(s, "x", lambda c: (c.z, c.y))  # noqa: E731 - the highest edge along x, nearest to +y

    def top(shape):
        """The highest level face."""
        return -max((round(f.CenterOfMass.z, 5), -i) for i, f in enumerate(shape.Faces, 1)
                    if type(f.Surface).__name__ == "Plane" and abs(abs(f.normalAt(0, 0).z) - 1) < 1e-6)[1]

    # ------------------------------------------------------------- what a person does
    def pick(name, sub="", more=()):
        obj = FoamApp.ActiveDocument.getObject(name)
        body = obj.getParentGeoFeatureGroup() if sub else None
        FoamGui.Selection.clearSelection()
        settle(0.3)
        if body is not None:  # a click in the view names the Body and the feature inside it
            FoamGui.Selection.addSelection(obj.Document.Name, body.Name, "%s.%s" % (name, sub))
        else:
            FoamGui.Selection.addSelection(obj.Document.Name, name, sub)
        for other in more:
            FoamGui.Selection.addSelection(obj.Document.Name, other)
        settle(0.8)

    def tool(command, **fields):
        """The ribbon's button, the values in its form, Enter in the last (Done without values); the solid made."""
        doc = FoamApp.ActiveDocument
        names = {o.Name for o in doc.Objects}
        window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command).click()
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is None or not hasattr(dock, "_foamcad_fields"):
            raise RuntimeError("%s opened no form" % command)
        for key, value in fields.items():
            field = dock._foamcad_fields[key][0]
            if isinstance(value, bool):
                field.setChecked(value)
            elif isinstance(value, str):
                field.setCurrentText(value)
            else:
                field.setValue(value)
            settle(0.8)
        if fields:
            field.setFocus()
            settle(0.2)
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        else:
            next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") == "Done").click()
        if not wait_for(lambda: {o.Name for o in doc.Objects} - names, 90):
            raise RuntimeError("%s made nothing: %s" % (command, dock._foamcad_status.text()))
        settle(2.0)
        QtTest.QTest.keyClick(window, QtCore.Qt.Key_Escape)
        settle(0.5)
        new = [o for o in doc.Objects if o.Name not in names]
        print("    ribbon %s made %s" % (command, [(o.Name, o.TypeId) for o in new]), flush=True)
        solid = [o.Name for o in new if o.isDerivedFrom("Part::Feature") and o.TypeId != "PartDesign::Body"
                 and not o.isDerivedFrom("App::DatumElement") and getattr(o.Shape, "Solids", None)]
        if not solid:
            raise RuntimeError("%s made no solid" % command)
        return solid[-1]

    def show(doc):
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)

    def sketch(name, w, z=0.0, x=0.0):
        return run("CAD.SKETCH.CONSTRAIN", name=name, width=mm(w), height=mm(w + 4), plane="XY",
                   position=[mm(x), mm(0), mm(z)]).created[0].identifier

    def fillet(base, where, radius):
        pick(base, "Edge%d" % where(FoamApp.ActiveDocument.getObject(base).Shape))
        return tool("FoamCAD_Fillet", radius=radius), where, radius

    def chamfer(base, where, size):
        pick(base, "Edge%d" % where(FoamApp.ActiveDocument.getObject(base).Shape))
        return tool("FoamCAD_Chamfer", distance=size), where, size

    def shell(base, wall):
        pick(base, "Face%d" % top(FoamApp.ActiveDocument.getObject(base).Shape))
        return tool("FoamCAD_Shell", thickness=wall), top, wall

    def sketch_on(base, name, w):
        """The operation the ribbon's sketch on a picked face runs, then the ribbon's Pull."""
        face = top(FoamApp.ActiveDocument.getObject(base).Shape)
        made = run("CAD.SKETCH.CONSTRAIN", name=name, width=mm(w), height=mm(w + 1), support=base,
                   support_face=face).created[0].identifier
        pick(made)
        tool("FoamCAD_Pull", distance=5.0)
        return made, top, 0.0

    def set_sketch(name, old, new):
        """The dimension of `old` mm typed anew; a sketch in the window opens the same operation."""
        at = [i for i, c in enumerate(FoamApp.ActiveDocument.getObject(name).Constraints)
              if c.Type.startswith("Distance") and c.Driving and abs(c.Value - old) < 1e-6]
        run("CAD.SKETCH.CONSTRAINT.SET", sketch=name, constraint=at[0], value=mm(new))
        settle(4)

    def set_property(name, prop, number):
        """Select the feature, click the value in Properties, type, Enter."""
        doc = FoamApp.ActiveDocument
        FoamGui.Selection.clearSelection()
        settle(0.5)
        panel = window.findChild(QtWidgets.QDockWidget, "FoamCADProperties")
        if panel is None or not panel.isVisible():
            from Gui.ribbon import _run
            _run("ui:properties")
            settle(1.0)
        FoamGui.Selection.addSelection(doc.Name, name)
        settle(1.5)
        tree = next(w for w in window.findChildren(QtWidgets.QTreeView) if w.objectName() == "propertyEditorData")
        above = tree.parentWidget()
        while above is not None:
            if isinstance(above, QtWidgets.QTabWidget):
                above.setCurrentIndex(next((i for i in range(above.count()) if above.widget(i) is tree
                                            or above.widget(i).isAncestorOf(tree)), above.currentIndex()))
            above = above.parentWidget()
        settle(0.5)
        model = _qt_live.view_model(tree)
        tree.expandAll()
        stack, cell = [QtCore.QModelIndex()], None
        while stack and cell is None:
            parent = stack.pop()
            for row in range(model.rowCount(parent)):
                index = model.index(row, 0, parent)
                if str(model.data(index, QtCore.Qt.DisplayRole)).replace(" ", "") == prop:
                    cell = model.index(row, 1, parent)
                    break
                stack.append(index)
        if cell is None:
            raise RuntimeError("Properties shows no %s of %s" % (prop, name))
        tree.scrollTo(cell)
        settle(0.3)
        for _ in range(5):  # a window that comes to the front meanwhile closes the field: click again
            QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                    tree.visualRect(cell).center())
            settle(0.6)
            spin = next((s for s in tree.findChildren(QtWidgets.QAbstractSpinBox) if s.isVisible()), None)
            if spin is not None:
                break
        if spin is None:
            raise RuntimeError("the value of %s opened no number field" % prop)
        print("    Properties shows %s = %s" % (prop, spin.text()), flush=True)
        spin.setFocus()
        spin.selectAll()
        QtTest.QTest.keyClicks(spin, "%g" % number)
        settle(0.4)
        try:
            shown = spin.text()
            QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
        except RuntimeError:  # another window came to the front: the field closes and takes what was typed
            shown = "closed before Enter"
        if not wait_for(lambda: abs(getattr(doc.getObject(name), prop).Value - number) < 1e-9, 15):
            raise RuntimeError("%s.%s did not take %g: it is %s, the field reads %r, undo steps %s, selected %s" % (
                name, prop, number, getattr(doc.getObject(name), prop), shown, list(doc.UndoNames)[:3],
                [o.Name for o in FoamGui.Selection.getSelection()]))
        settle(4)

    # ------------------------------------------------------------- the judgement
    def tell(what, rounds, lost=()):
        """Every round is right; those in `lost` are failed and name their edge as missing."""
        doc = FoamApp.ActiveDocument
        wait_for(lambda: not any("Touched" in o.State and "Invalid" not in o.State for o in doc.Objects), 60)
        broken = [o.Name for o in doc.Objects if "Invalid" in o.State]
        broken = [name for name in broken if name not in lost]
        for name, where, radius in rounds:
            o = doc.getObject(name)
            if name in lost:
                subs = list(o.EdgeLinks[1])
                check(what, "Invalid" in o.State and subs and all(sub.startswith("?") for sub in subs),
                      "%s stays marked as lost: state %s, link %s" % (name, o.State, subs))
                continue
            if o is None:
                check(what, False, "%s is not in the document" % name)
                continue
            if where is top:
                base, subs = o.Faces if hasattr(o, "Faces") else o.AttachmentSupport[0]
                number, kind = top(base.Shape), "Face"
                middle = base.Shape.Faces[number - 1].CenterOfMass
            else:
                base, subs = o.EdgeLinks if hasattr(o, "EdgeLinks") else o.Base
                number, kind = where(base.Shape), "Edge"
                middle = base.Shape.Edges[number - 1].CenterOfMass
            away = min(f.distToShape(Part.Vertex(middle))[0] for f in o.Shape.Faces) if o.Shape.Faces else 0.0
            if where is not top:
                there, said = 0.05 * radius < away < radius, "the edge is cut off"
            elif radius:
                there, said = away > radius, "the face is open"
            else:
                there, said = abs(o.Placement.Base.z - middle.z) < 1e-6, "the sketch lies on the face"
            table = base.Shape.Hasher
            check(what, not broken and o.isValid() and o.Shape.isValid() and there
                  and list(subs) == ["%s%d" % (kind, number)],
                  "%s (%s) on %s: failed features %s, link %s, by its place %s%d, %s %s, strings %s, name %s" % (
                      name, o.TypeId, base.Name, broken or "none", list(subs), kind, number, said, there,
                      None if table is None else table.Size,
                      base.Shape.getElementMappedName("%s%d" % (kind, number))[:60]))

    def history(command, name, prop, number):
        """Undo or redo until the property reads `number`: the steps it took."""
        for step in range(1, 5):
            FoamGui.runCommand(command)
            settle(4)
            if abs(getattr(FoamApp.ActiveDocument.getObject(name), prop).Value - number) < 1e-9:
                return step
        raise RuntimeError("%s did not bring %s back to %g" % (command, prop, number))

    # ------------------------------------------------- the models: rounds, (feature, property, its next length),
    # ------------------------------------------------- (sketch, old, new)
    def pad_one():
        pad = sketch_tool("SA", 40, "FoamCAD_Pad", length=20.0)
        return [fillet(pad, corner, 3.0)], (pad, "Length", 30), ("SA", 40, 60)

    def pull_one():
        pull = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        return [fillet(pull, corner, 3.0)], (pull, "Distance", 30), ("SA", 40, 60)

    def pad_two():
        pad = sketch_tool("SA", 40, "FoamCAD_Pad", length=20.0)
        first = fillet(pad, corner, 3.0)
        return [first, fillet(first[0], front, 2.0)], (pad, "Length", 30), ("SA", 40, 60)

    def pull_two():
        pull = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        first = fillet(pull, corner, 3.0)
        return [first, fillet(first[0], front, 2.0)], (pull, "Distance", 30), ("SA", 40, 60)

    def two_rounds(base):
        first = fillet(base, front, 1.5)
        return [first, fillet(first[0], corner, 3.0)]

    def combined_pulls():
        first = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        second = sketch_tool("SB", 12, "FoamCAD_Pull", result_policy="New body", distance=40.0)
        pick(first, more=[second])
        return two_rounds(tool("FoamCAD_DirectCombineMerge")), (first, "Distance", 22), ("SB", 12, 14)

    def combined_once():
        """One round only, the shortest way there."""
        first = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        second = sketch_tool("SB", 12, "FoamCAD_Pull", result_policy="New body", distance=40.0)
        pick(first, more=[second])
        return [fillet(tool("FoamCAD_DirectCombineMerge"), corner, 3.0)], (first, "Distance", 22), ("SB", 12, 14)

    def combined_pads():
        first = sketch_tool("SA", 40, "FoamCAD_Pad", length=20.0)
        second = sketch_tool("SB", 12, "FoamCAD_Pad", merge=False, length=40.0)
        doc = FoamApp.ActiveDocument
        pick(doc.getObject(first).getParentGeoFeatureGroup().Name,
             more=[doc.getObject(second).getParentGeoFeatureGroup().Name])
        return two_rounds(tool("FoamCAD_DirectCombineMerge")), (first, "Length", 22), ("SB", 12, 14)

    def lofted():
        """The Loft button on two sketches; a loft has no length of its own, so only a sketch is edited."""
        pick(sketch("S0", 40), more=[sketch("S1", 30, 25)])
        first = fillet(tool("FoamCAD_Loft"), front, 1.5)
        return [first, fillet(first[0], back, 1.25)], None, ("S1", 30, 33)

    def chamfered():
        first = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        second = sketch_tool("SB", 12, "FoamCAD_Pull", result_policy="New body", distance=40.0)
        pick(first, more=[second])
        cut = chamfer(tool("FoamCAD_DirectCombineMerge"), front, 1.5)
        return [cut, chamfer(cut[0], corner, 3.0)], (first, "Distance", 22), ("SB", 12, 14)

    def shelled_pad():
        pad = sketch_tool("SA", 40, "FoamCAD_Pad", length=20.0)
        return [shell(pad, 1.5)], (pad, "Length", 30), ("SA", 40, 60)

    def shelled():
        first = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        second = sketch_tool("SB", 12, "FoamCAD_Pull", result_policy="New body", distance=40.0)
        pick(first, more=[second])
        return [shell(tool("FoamCAD_DirectCombineMerge"), 1.5)], (first, "Distance", 22), ("SB", 12, 14)

    def sketched_pad():
        pad = sketch_tool("SA", 40, "FoamCAD_Pad", length=20.0)
        return [sketch_on(pad, "OnFace", 9)], (pad, "Length", 30), ("SA", 40, 60)

    def sketched():
        first = sketch_tool("SA", 40, "FoamCAD_Pull", distance=20.0)
        second = sketch_tool("SB", 12, "FoamCAD_Pull", result_policy="New body", distance=40.0)
        pick(first, more=[second])
        return [sketch_on(tool("FoamCAD_DirectCombineMerge"), "OnFace", 9)], (second, "Distance", 42), ("SB", 12, 14)

    def loose_pad():
        sketch("SA", 40)
        run("CAD.PAD", profile="SA", length=mm(20), name="A", body=False)
        return [fillet("A", corner, 3.0)], ("A", "LengthFwd", 30), ("SA", 40, 60)

    def fused():
        sketch("SA", 40)
        run("CAD.PAD", profile="SA", length=mm(20), name="A", body=False)
        sketch("SB", 12)
        run("CAD.PAD", profile="SB", length=mm(40), name="B", body=False)
        run("CAD.BOOLEAN.FUSE", base="A", tools=["B"], name="Fu", refine=False)
        first = fillet("Fu", front, 1.5)
        return [first, fillet(first[0], corner, 3.0)], ("A", "LengthFwd", 22), ("SB", 12, 14)

    def loft():
        sketch("SA", 40)
        run("CAD.PAD", profile="SA", length=mm(20), name="A", body=False)
        sketch("SB0", 14, -5)
        sketch("SB1", 12, 40)
        run("CAD.LOFT", sections=["SB0", "SB1"], solid=True, ruled=False, name="B")
        run("CAD.BOOLEAN.FUSE", base="A", tools=["B"], name="Fu", refine=False)
        first = fillet("Fu", front, 1.5)
        return [first, fillet(first[0], corner, 3.0)], ("A", "LengthFwd", 22), ("SB1", 12, 13)

    def sketch_tool(name, w, command, x=0.0, **fields):
        pick(sketch(name, w, x=x))
        return tool(command, **fields)

    def in_turn(command, field, prop, two_documents):
        """Two bodies, in one document or in two open ones, their lengths typed in turn; both judged each time."""
        parts = []
        for i in range(2):
            if two_documents or not i:
                doc = FoamApp.newDocument("Turn%d" % i)
                show(doc)
                settle(6)
            solid = sketch_tool("S%d" % i, 40 + 10 * i, command, x=0.0 if two_documents else 90.0 * i, **{field: 20.0})
            parts.append((doc, solid, [fillet(solid, corner, 3.0)]))

        def both(what):
            for doc, _solid, rounds in parts:
                show(doc)
                settle(0.5)
                tell("%s, %s" % (what, doc.Name), rounds)

        both("as made")
        for number in (30, 25, 34):
            for i, (doc, solid, _rounds) in enumerate(parts):
                show(doc)
                settle(0.5)
                set_property(solid, prop, number)
                both("body %d %s %g" % (i + 1, prop, number))

    def put_back(name, where):
        """What a person does with a lost round: double-click it in the tree, see the edge ticked, OK."""
        o = FoamApp.ActiveDocument.getObject(name)
        o.ViewObject.doubleClicked()
        settle(3)
        models = (_qt_live.view_model(v) for v in window.findChildren(QtWidgets.QTreeView)
                  if v.objectName() == "treeView" and v.isVisible())
        model = next(m for m in models if m is not None and m.columnCount() >= 2)
        state = lambda row: model.index(row, 0).data(QtCore.Qt.CheckStateRole)  # noqa: E731
        ticked = [model.index(row, 0).data() for row in range(model.rowCount())
                  if int(getattr(state(row), "value", state(row)) or 0) == 2]
        edge = "Edge%d" % where(o.EdgeLinks[0].Shape)
        check("put back", ticked == [edge], "%s: the panel ticks %s, by its place %s" % (name, ticked, edge))
        next(b for box in window.findChildren(QtWidgets.QDialogButtonBox) if box.isVisible() for b in box.buttons()
             if box.buttonRole(b) == QtWidgets.QDialogButtonBox.AcceptRole).click()
        settle(6)

    def old_file(kind):
        """Two Pulls combined with two rounds and a loose pad with one, saved by the published 1.1.6."""
        path = shutil.copy(Path(__file__).parent / "fixtures" / ("bug5054_%s_1f.foamcad" % kind), folder)
        show(FoamApp.openDocument(path))
        settle(8)
        rounds = [("Fillet", front, 1.5), ("Fillet001", corner, 3.0), ("Fillet002", corner, 3.0)]
        lost = ("Fillet001", "Fillet002") if kind == "broken" else ()
        tell("opened", rounds, lost)
        doc = FoamApp.ActiveDocument
        side = next(c.Value for c in doc.SB.Constraints if c.Type.startswith("Distance") and c.Driving)
        # the worker processes start from a copy of the file as it was saved: they must get what opening it repaired
        entry = lambda: job_host.host().entries.get(doc.Name)  # noqa: E731
        master = lambda: entry().scheduler.executor.master  # noqa: E731
        holding = lambda: [n for n in entry().scheduler.executor.pool.slots  # noqa: E731
                           if entry().scheduler.executor._holding(n)] if entry() else []
        check("opened", wait_for(lambda: len(holding()) >= 2, 240), "worker copies that hold the document: %s" % holding())
        first = len(master().events)
        print("    sent to the workers:", master().events, flush=True)

        def lengths(distance, height, gone=()):
            set_property("PullResult", "Distance", distance)
            set_property("Loose", "LengthFwd", height)
            tell("lengths %g and %g typed" % (distance, height), rounds, gone)

        def next_side(gone=()):
            nonlocal side
            set_sketch("SB", side, side + 1)
            side += 1
            tell("sketch %g -> %g" % (side - 1, side), rounds, gone)

        def in_step(what):
            """The workers follow each edit by its change alone; none lost its place or was sent the document again."""
            wait_for(lambda: len(holding()) >= 2, 60)
            events = [e for e in master().events[first:] if e["kind"] != "delta"]
            check(what, not [e for e in events if e["kind"] in ("resync", "snapshot", "export-failed")]
                  and len(holding()) >= 2, "the workers' copies are in step: %s, %s" % (holding(), events))

        sketch_tool("SN", 9, "FoamCAD_Pull", x=150.0, result_policy="New body", distance=7.0)
        tell("a new Pull beside it", rounds, lost)
        in_step("a new Pull beside it")
        if lost:
            lengths(26, 34, lost)
            next_side(lost)
            for name, where, _radius in rounds:
                if "Invalid" in doc.getObject(name).State:
                    put_back(name, where)
            tell("all put back", rounds)
        lengths(25, 33)
        lengths(21, 28)
        history("Std_Undo", "PullResult", "Distance", 25)
        tell("undone", rounds)
        history("Std_Redo", "Loose", "LengthFwd", 28)
        tell("redone", rounds)
        next_side()
        in_step("after the edits")
        doc.save()
        settle(1)
        FoamApp.closeDocument(doc.Name)
        settle(2)
        show(FoamApp.openDocument(path))
        settle(8)
        tell("saved and opened again", rounds)
        set_property("PullResult", "Distance", 24)
        tell("opened again, Distance 24", rounds)

    def close_all():
        for left in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(left)
        settle(1)

    folder = tempfile.mkdtemp(prefix="bug5054_")
    parts = {1: (pad_one, pull_one, pad_two, pull_two), 2: (combined_pulls, combined_pads, lofted, chamfered),
             3: (loose_pad, fused, loft), 5: (combined_once, shelled_pad, shelled, sketched_pad, sketched)}
    for model in parts.get(PART, ()):
        print("== " + model.__name__, flush=True)
        try:
            doc = FoamApp.newDocument("Keep_" + model.__name__)
            show(doc)
            settle(6)
            rounds, length, (drawing, width, wider) = model()
            tell("as made", rounds)
            if length:
                name, prop, new = length
                for number in (new, new - 3, new):  # the names changed at the first edit, and otherwise at a later one
                    set_property(name, prop, number)
                    tell("%s %g typed in Properties" % (prop, number), rounds)
                steps = history("Std_Undo", name, prop, new - 3)
                tell("undone (%d)" % steps, rounds)
                steps = history("Std_Redo", name, prop, new)
                tell("redone (%d)" % steps, rounds)
            set_sketch(drawing, width, wider)
            tell("sketch %g -> %g" % (width, wider), rounds)
            path = os.path.join(folder, doc.Name + ".foamcad")
            doc.saveAs(path)
            settle(1)
            FoamApp.closeDocument(doc.Name)
            settle(2)
            doc = FoamApp.openDocument(path)
            show(doc)
            settle(8)
            tell("opened again", rounds)
            if length:
                set_property(name, prop, new + 3)
                tell("opened again, %s %g" % (prop, new + 3), rounds)
            set_sketch(drawing, wider, width)
            tell("opened again, sketch %g" % width, rounds)
        except Exception as exc:  # noqa: BLE001 - one model that stops is one red row, the others still run
            check(model.__name__, False, "stopped: %s: %s" % (type(exc).__name__, str(exc)[:300]))
            traceback.print_exc()
        close_all()
    turns = (("FoamCAD_Pad", "length", "Length"), ("FoamCAD_Pull", "distance", "Distance")) if PART == 4 else ()
    for command, field, prop in turns:
        for two_documents in (False, True):
            what = "%s, %s in turn" % (command[8:], "two documents" if two_documents else "two bodies")
            print("== " + what, flush=True)
            try:
                in_turn(command, field, prop, two_documents)
            except Exception as exc:  # noqa: BLE001
                check(what, False, "stopped: %s: %s" % (type(exc).__name__, str(exc)[:300]))
                traceback.print_exc()
            close_all()
    for kind in ("right", "broken") if PART == 6 else ():
        print("== old file, " + kind, flush=True)
        try:
            old_file(kind)
        except Exception as exc:  # noqa: BLE001
            check("old file, " + kind, False, "stopped: %s: %s" % (type(exc).__name__, str(exc)[:300]))
            traceback.print_exc()
        close_all()
    print("BUG-5054 part %d: %d passed, %d failed" % (PART, count["PASS"], count["FAIL"]), flush=True)
    return 1 if count["FAIL"] else 0


if __name__ in ("__main__", "bug5054_round_keeps_edge_gui_check"):
    sys.exit(main())
