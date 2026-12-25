# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: undo-step counts of two CFD prep tools (ISSUE-25).

* Create Enclosure with "Subtract the selected bodies" is one user action, so
  Done must add exactly one undo step; one Std_Undo removes both the enclosure
  and the cut, and one Std_Redo brings both back.
* Surface Quality (Measure > Quality) models nothing, so neither Done nor
  Cancel may touch the undo stack; the face colours are still restored.

Both tools are driven through their GUI commands and Options panels.

N9-04 (PLAN-015 W1) adds: one commit per completed action when Enter and OK arrive
together; a tool switch that leaves history alone; 100 edit / Std_Undo / Std_Redo cycles
over two real documents, asserting model content at every boundary. The BUG-1440 and
BUG-1442 rows were known-red in W1 and are plain checks since the lead's fixes.

    python Distribution/gui_evidence.py --script Test/undo_steps_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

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

    def face_colours(body):
        view = body.ViewObject
        try:
            return list(view.DiffuseColor)
        except AttributeError:  # upstream 1.1 dropped it; ShapeAppearance replaced it
            return [tuple(m.DiffuseColor) for m in view.ShapeAppearance]

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def pump(n=20):
        for _ in range(n):
            app.processEvents()
        wait_idle()

    def dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def mm(v):
        return Quantity(float(v), "mm")

    def stack(doc):
        return doc.UndoCount, list(doc.UndoNames)

    def names(doc):
        return sorted(o.Name for o in doc.Objects)

    def box(size, x=0.0):
        r = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(size), width=mm(size),
                   height=mm(size), position=(mm(x), mm(0), mm(0))))
        return r.created[0].identifier

    def open_tool(doc, command, targets):
        FoamGui.Selection.clearSelection()
        for name in targets:
            FoamGui.Selection.addSelection(doc.Name, name)
        FoamGui.runCommand(command, 0)
        pump()
        d = dock()
        if d is not None:
            d._foamcad_preview_timer.stop()
        return d

    # -- Create Enclosure + Subtract --------------------------------------
    doc = FoamApp.newDocument("UndoStepsEnclosure")
    try:
        FoamApp.setActiveDocument(doc.Name)
        obstacles = [box(10), box(10, 30)]
        pump()
        d = open_tool(doc, "FoamCAD_EnclosureBox", obstacles)
        check("Create Enclosure opens its Options panel", d is not None)
        d._foamcad_fields["subtract_obstacles"][0].setChecked(True)
        d._foamcad_preview_timer.stop()
        before_names, before = names(doc), stack(doc)
        d._foamcad_apply_button.click()
        pump(40)
        after_names, after = names(doc), stack(doc)
        print("ENCLOSURE undo before %s after %s" % (before, after), flush=True)
        cut = [n for n in after_names if n not in before_names]
        solids = [doc.getObject(n) for n in cut if doc.getObject(n).TypeId == "Part::Cut"]
        check("Done created the enclosure and the cut (%s)" % cut, len(cut) >= 2 and solids)
        check("Done with Subtract adds exactly one undo step (%d -> %d)"
              % (before[0], after[0]), after[0] == before[0] + 1)
        FoamGui.runCommand("Std_Undo", 0)
        pump(40)
        check("one undo removes both the enclosure and the cut (%s)"
              % sorted(set(names(doc)) - set(before_names)), names(doc) == before_names)
        check("undo stack is back to where it was", stack(doc) == before)
        FoamGui.runCommand("Std_Redo", 0)
        pump(40)
        check("one redo restores both (%s)" % sorted(set(names(doc)) - set(before_names)),
              names(doc) == after_names)
        restored = doc.getObject(solids[0].Name) if solids else None
        check("the redone cut is the obstacle-free enclosure",
              restored is not None and restored.Shape.isValid()
              and len(restored.Shape.Solids) == 1)
    except Exception:
        traceback.print_exc()
        check("enclosure fixture completes without exception", False)
    finally:
        if dock() is not None:
            dock()._foamcad_close()
        FoamApp.closeDocument(doc.Name)

    # -- Surface Quality: Done and Cancel ---------------------------------
    doc = FoamApp.newDocument("UndoStepsQuality")
    try:
        FoamApp.setActiveDocument(doc.Name)
        body = doc.getObject(box(10))
        pump()
        original = list(face_colours(body))
        before = stack(doc)

        d = open_tool(doc, "FoamCAD_SurfaceQuality", [body.Name])
        check("Surface Quality opens its Options panel", d is not None)
        d._foamcad_apply_button.click()
        pump(40)
        # BUG-1440 (R4-B): the hand-over runs from the analysis's result callback, then a 0 ms timer, so under load
        # it lands after one pump; wait (bounded) for the Curvature Map form instead of reading the retiring one.
        import time
        end = time.monotonic() + 20.0
        while time.monotonic() < end and getattr(dock(), "_foamcad_tool_id", "") != "CurvatureMap":
            pump(5)
            time.sleep(0.05)
        handed = dock()
        # PLAN-021 A4-21: Surface Quality opens the analysis's own tool (Curvature by default)
        check("Done opens Curvature Map on the selection (%r)" % getattr(handed, "_foamcad_tool_id", None),
              handed is not None and getattr(handed, "_foamcad_tool_id", "") == "CurvatureMap")
        check("the hand-over adds no undo step", stack(doc) == before)
        if handed is not None:
            handed._foamcad_preview()
            pump()
            handed._foamcad_close()
            pump(20)
            print("QUALITY undo before %s after Cancel %s" % (before, stack(doc)), flush=True)
            check("Cancel in the opened tool restores the colours (BUG-1440)",
                  list(face_colours(body)) == original)
            check("Cancel leaves the undo stack unchanged", stack(doc) == before)
    except Exception:
        traceback.print_exc()
        check("surface-quality fixture completes without exception", False)
    finally:
        if dock() is not None:
            dock()._foamcad_close()
        FoamApp.closeDocument(doc.Name)

    from PySide6 import QtCore, QtTest

    def activate(document):
        FoamApp.setActiveDocument(document.Name)
        FoamGui.setActiveDocument(document.Name)
        pump()

    def content(document):
        def shape(o):
            sh = getattr(o, "Shape", None)
            return None if sh is None or sh.isNull() else (round(sh.Volume, 6), len(sh.Faces))
        return sorted((o.Name, o.TypeId, shape(o)) for o in document.Objects)

    def unwind(document, steps):
        for _ in range(steps):
            FoamGui.runCommand("Std_Undo", 0)
            pump(10)

    # -- One commit per completed action (N9-04) ---------------------------
    doc = FoamApp.newDocument("UndoStepsDouble")
    try:
        activate(doc)
        obstacles = [box(10)]
        pump()
        base_content, base = content(doc), stack(doc)

        def fresh(keep_open):
            d = open_tool(doc, "FoamCAD_EnclosureBox", obstacles)
            keep = [c for c in d.findChildren(QtWidgets.QCheckBox) if c.text() == "Keep tool open"]
            keep[0].setChecked(keep_open)
            field = next(w for w, _ in d._foamcad_fields.values() if w.isEnabled())
            return d, field

        def typed(d):
            """Type a value, so that one Enter commits (D5) and the second click has a commit to race with."""
            box_ = d._foamcad_fields["upstream"][0]
            box_.setFocus()
            box_.selectAll()
            QtTest.QTest.keyClicks(box_, "33")
            return box_

        # Enter alone must commit (otherwise the next cases would pass vacuously). D5 (owner 2026-11-24): on
        # untouched values the first Enter asks, the second commits.
        d, field = fresh(False)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        pump(20)
        check("the first Enter on untouched values commits nothing (%d -> %d)" % (base[0], doc.UndoCount),
              doc.UndoCount == base[0])
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        pump(60)
        check("Enter alone commits exactly one undo step (%d -> %d)" % (base[0], doc.UndoCount),
              doc.UndoCount == base[0] + 1)
        unwind(doc, doc.UndoCount - base[0])
        check("and one Std_Undo restores the exact content", content(doc) == base_content)

        # Enter, then OK before the queued Enter has run: the tool closes after the first.
        d, field = fresh(False)
        field = typed(d)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        d._foamcad_apply_button.click()
        pump(60)
        check("Enter + OK (tool closes) commits exactly one undo step (%d -> %d)"
              % (base[0], doc.UndoCount), doc.UndoCount == base[0] + 1)
        unwind(doc, doc.UndoCount - base[0])
        check("and undo restores the exact content", content(doc) == base_content)

        # Same with Keep tool open: the closed flag, the only guard, never trips.
        d, field = fresh(True)
        field = typed(d)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        d._foamcad_apply_button.click()
        pump(60)
        steps = doc.UndoCount - base[0]
        print("DOUBLE COMMIT keep-open: %d undo steps from Enter + OK" % steps, flush=True)
        # BUG-1442: Gui/options_host.py apply_values has no re-entry guard when the tool stays open.
        check("Enter + OK with Keep tool open commits exactly one undo step (BUG-1442)", steps == 1)
        if dock() is not None:
            dock()._foamcad_close()
        pump(20)
        unwind(doc, doc.UndoCount - base[0])
        check("undo back to the base content after the keep-open case", content(doc) == base_content)

        # Tool switch: opening another tool over an open one changes no history.
        body = doc.getObject(obstacles[0])
        d = open_tool(doc, "FoamCAD_EnclosureBox", obstacles)
        d._foamcad_preview()
        pump()
        first_tool = getattr(d, "_foamcad_tool_id", None)
        d2 = open_tool(doc, "FoamCAD_SurfaceQuality", [body.Name])
        check("a tool switch opens the new tool's panel",
              d2 is not None and getattr(d2, "_foamcad_tool_id", "") != first_tool)
        check("a tool switch adds no undo step and leaves the content",
              stack(doc) == base and content(doc) == base_content)
        if dock() is not None:
            dock()._foamcad_close()
        pump(20)
        check("closing the second tool leaves history and content untouched",
              stack(doc) == base and content(doc) == base_content)
    except Exception:
        traceback.print_exc()
        check("single-commit fixture completes without exception", False)
    finally:
        if dock() is not None:
            dock()._foamcad_close()
        FoamApp.closeDocument(doc.Name)

    # -- 100 edit / Std_Undo / Std_Redo cycles over two documents ----------
    docs = [FoamApp.newDocument("UndoCycleA"), FoamApp.newDocument("UndoCycleB")]
    try:
        for d_ in docs:
            d_.MaxUndoStackSize = 200  # the evidence profile has no seeded MaxUndoSize; stock depth is 20
            activate(d_)
        cycles_ok = 0
        for cycle in range(100):
            doc, other = docs[cycle % 2], docs[1 - cycle % 2]
            activate(doc)
            other_content, other_stack = content(other), stack(other)
            before_c, before_s = content(doc), stack(doc)
            box(5 + cycle)
            pump(10)
            after_c, after_s = content(doc), stack(doc)
            added = [row for row in after_c if row not in before_c]
            ok = (after_s[0] == before_s[0] + 1 and len(added) == 1
                  and abs(added[0][2][0] - float(5 + cycle) ** 3) < 1e-3)
            FoamGui.runCommand("Std_Undo", 0)
            pump(10)
            ok = ok and content(doc) == before_c and stack(doc) == before_s
            FoamGui.runCommand("Std_Redo", 0)
            pump(10)
            ok = ok and content(doc) == after_c and stack(doc)[0] == after_s[0]
            ok = ok and content(other) == other_content and stack(other) == other_stack
            if not ok:
                print("CYCLE %d (%s) FAILED: undo count before %d after %d now %d; other %d/%d" % (
                    cycle, doc.Name, before_s[0], after_s[0], doc.UndoCount, other_stack[0],
                    other.UndoCount), flush=True)
            cycles_ok += int(ok)
        check("100 edit/undo/redo cycles, two documents interleaved: exact content, one step, no leak (%d/100)"
              % cycles_ok, cycles_ok == 100)
        for d_ in docs:
            activate(d_)
            want = d_.UndoCount
            unwind(d_, want)
            check("%s unwinds to an empty model through %d Std_Undo presses" % (d_.Name, want),
                  d_.UndoCount == 0 and not [o for o in d_.Objects if o.TypeId.startswith("Part::")])
    except Exception:
        traceback.print_exc()
        check("two-document cycle fixture completes without exception", False)
    finally:
        for d_ in docs:
            FoamApp.closeDocument(d_.Name)

    print("UNDO STEPS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "undo_steps_gui_check"):
    sys.exit(main())
