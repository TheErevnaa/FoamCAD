# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check, PLAN-027 step 7 lane AR (Low rows of replays P13a/P13b/P13c).

- BUG-4104: Mirror Done with a Drawing page as the current view commits (no "getSceneGraph" refusal).
- BUG-4117: Mirror stays open after Done (Keep tool open); Undo leaves the camera where it was; a failed Shell says
  "The model is unchanged" once, without "rolled back" or the preview's "Preview#" name.
- BUG-4106: after a Shell commit the panel shows no "Not applied" under the success line.
- BUG-4107: with Inspect following the selection, edge and vertex picks are measured with no notifier.
- BUG-4108: Thicken with Keep tool open stays open on its result.
- BUG-4113: Horizontal on a vertical line says why in the prompt zone.
- BUG-4116: a polled autosave hold-off message expires on its own.
- BUG-4120: the model tree's menu on a component offers Open Part.
- BUG-4110: an agent open of the Mavic3 copy runs in slices (the GUI keeps beating); a camera fit over every
  visible object stays within the shared budget.
- BUG-3654: the ribbon Perspective button shows the camera mode after the button, its menu and a view_set change.
- BUG-4089: F5 in the active window says "nothing to recompute" on an up-to-date model and recomputes a touched one.
- BUG-4117 (Pattern): the Circular Pattern in-canvas Done commits one undo step, kept open or closed.

Run: python Distribution/gui_evidence.py --script Test/p27ar_rows_gui_check.py (the session record is the result).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback

PASS = FAIL = 0
MAVIC = r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\replays\results\P13b\work\p13b-Mavic3.foamcad"


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""))
    sys.stdout.flush()


def main():
    import FoamApp
    import FoamGui as Gui
    import Part
    from PySide6 import QtCore, QtGui, QtWidgets
    from job_wait import resolve, wait_idle

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    V = FoamApp.Vector

    def settle(n=20):
        for _ in range(n):
            app.processEvents()

    def pump(ms):
        end = time.monotonic() + ms / 1000.0
        while time.monotonic() < end:
            app.processEvents(QtCore.QEventLoop.AllEvents, 50)

    status = []
    window.statusBar().messageChanged.connect(lambda m: status.append(m) if m else None)

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_fields") else None

    def close_tool():
        dock = options()
        if dock is not None:
            dock._foamcad_close()
        Gui.Selection.clearSelection()
        settle()

    def keep_open(dock, on=True):
        boxes = [b for b in dock.findChildren(QtWidgets.QCheckBox) if b.text() == "Keep tool open"]
        if boxes:
            boxes[0].setChecked(on)
        return bool(boxes)

    def panel_text(dock):
        return " | ".join(w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text())

    def section(name, body):
        try:
            body()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(False, "%s ran to the end" % name)
        close_tool()

    doc = FoamApp.newDocument("P27AR")
    Gui.updateGui()

    def body_box(name, *size, at=V(0, 0, 0)):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = Part.makeBox(*size, at)
        doc.recompute()
        settle()
        return obj

    from PySide6 import QtTest
    from Gui import notices

    def view_widget():
        mdi = window.findChild(QtWidgets.QMdiArea)
        sub = mdi.activeSubWindow() if mdi is not None else None
        return sub.widget() if sub is not None else window

    # every notice recorded from here on, oldest first (NOTICES.entries() is newest first and capped)
    heard = []
    _record = notices.NOTICES.record

    def _hear(text, *args, **kwargs):
        heard.append(" ".join(str(text or "").split()))
        return _record(text, *args, **kwargs)

    notices.NOTICES.record = _hear

    def notices_since(count):
        return heard[count:]

    # ---- BUG-3654: the ribbon Perspective button shows the camera mode, by every route that changes it ----
    def perspective():
        from Gui.view_tools import _view_set

        body_box("CamBox", 10, 10, 10, at=V(0, -40, 0))
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_PerspectiveCamera")
        check(button is not None, "fixture: the ribbon has the Perspective button")
        if button is None:
            return
        view = Gui.activeDocument().activeView()

        def state():
            return "camera %s, button checkable %s checked %s" % (view.getCameraType(), button.isCheckable(),
                                                                   button.isChecked())

        menu = button.menu()
        ortho = next((a for a in (menu.actions() if menu is not None else ())
                      if a.text().replace("&", "") == "Orthographic"), None)
        check(ortho is not None, "fixture: the Perspective button's menu has Orthographic")
        steps = (("the ribbon button", lambda: button.click(), "Perspective"),
                 ("the menu's Orthographic", lambda: ortho.trigger(), "Orthographic"),
                 ("view_set projection=perspective", lambda: _view_set(doc, view, {"projection": "perspective"}),
                  "Perspective"),
                 ("view_set projection=orthographic", lambda: _view_set(doc, view, {"projection": "orthographic"}),
                  "Orthographic"))
        for how, run, camera in steps:
            run()
            pump(1500)
            check(view.getCameraType() == camera and button.isCheckable() and button.isChecked() is (camera == "Perspective"),
                  "BUG-3654: after %s the button shows %s" % (how, camera), state())

    section("Perspective", perspective)

    # ---- BUG-4089: the F5 key ----
    def f5():
        box = doc.addObject("Part::Box", "F5Box")
        doc.recompute()
        pump(800)
        touched = [o.Name for o in doc.Objects if "Touched" in (o.State or [])]
        print("F5 fixture: mustExecute %s, touched %s" % (doc.mustExecute(), touched))
        # the user's F5 reaches the 3D view of the active window; the shortcut is window-wide and needs it active
        window.activateWindow()
        window.raise_()
        pump(500)
        if QtWidgets.QApplication.activeWindow() is not window:
            # Windows may refuse the foreground change to a background process; make it active at Qt level
            QtWidgets.QApplication.setActiveWindow(window)
            pump(300)
        target = view_widget()
        graphics = target.findChild(QtWidgets.QGraphicsView)
        target = graphics.viewport() if graphics is not None else target
        target.setFocus()
        settle()
        print("F5 target %s, active window %s" % (type(target).__name__, QtWidgets.QApplication.activeWindow() is window))
        count, shown = len(heard), len(status)
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_F5)
        pump(1500)
        said = status[shown:] + notices_since(count)
        print("F5 on an up-to-date model said: %s" % said)
        check(any("nothing to recompute" in t for t in said),
              "BUG-4089: the F5 key on an up-to-date model says nothing needs a recompute", str(said)[:400])
        box.Length = 25
        count, shown = len(heard), len(status)
        window.activateWindow()
        if QtWidgets.QApplication.activeWindow() is not window:
            QtWidgets.QApplication.setActiveWindow(window)
        target.setFocus()
        pump(300)
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_F5)
        wait_idle()
        pump(2500)
        said = status[shown:] + notices_since(count)
        print("F5 on a touched model said: %s" % said)
        check(abs(box.Shape.BoundBox.XLength - 25.0) < 1e-6 and "Touched" not in (box.State or []),
              "BUG-4089: the F5 key on a touched model recomputes it", "%s %s" % (box.Shape.BoundBox.XLength,
                                                                               box.State))
        doc.removeObject(box.Name)
        doc.recompute()
        settle()

    section("F5", f5)

    # ---- BUG-4117 remainder: Circular Pattern committed with the in-canvas card's Done ----
    def pattern_card():
        from Gui import toolmode

        for keep in (True, False):
            box = body_box("PatBox%d" % int(keep), 8, 8, 8, at=V(30, 0, 0) if keep else V(30, 0, 30))
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, box.Name)
            settle()
            Gui.runCommand("FoamCAD_PatternCircular")
            settle(40)
            pump(1500)
            dock = options()
            check(dock is not None and dock._foamcad_tool_id == "Pattern", "Circular Pattern opened its panel",
                  getattr(dock, "_foamcad_tool_id", "none"))
            if dock is None:
                return
            keep_open(dock, keep)
            done = [b for b in window.findChildren(QtWidgets.QToolButton, "FoamCADPillDone") if b.isVisible()]
            card = done[0].parentWidget() if done else None
            print("pattern card: %d visible Done button(s); card label %r" % (
                len(done), card.findChild(QtWidgets.QLabel).text() if card is not None else None))
            check(bool(done), "fixture: the in-canvas card with Done is shown")
            if not done:
                return
            before, objects, shown = doc.UndoCount, len(doc.Objects), len(status)
            count = len(heard)
            done[0].click()
            wait_idle()
            pump(2500)
            said = status[shown:] + notices_since(count)
            after = options()
            armed = toolmode.armed()
            print("pattern card Done (keep %s): undo %d -> %d, objects %d -> %d, panel %s, armed %s, said %s" % (
                keep, before, doc.UndoCount, objects, len(doc.Objects), getattr(after, "_foamcad_tool_id", None),
                getattr(armed, "tool_id", armed), said))
            check(doc.UndoCount == before + 1, "BUG-4117: the card's Done commits the pattern as one undo step "
                  "(Keep tool open %s)" % keep, "undo %d -> %d" % (before, doc.UndoCount))
            check(not any("Not applied" in t or "Rejected" in t for t in said),
                  "BUG-4117: the card's Done reports no refusal (Keep tool open %s)" % keep, str(said)[:400])
            if keep:
                check(after is not None and armed is not None,
                      "BUG-4117: with Keep tool open the tool goes back to targeting after the card's Done",
                      "%s / %s" % (getattr(after, "_foamcad_tool_id", None), getattr(armed, "tool_id", armed)))
            else:
                check(after is None or getattr(after, "_foamcad_tool_id", "") != "Pattern",
                      "BUG-4117: without Keep tool open the card's Done closes the tool",
                      getattr(after, "_foamcad_tool_id", "closed"))
            close_tool()
            toolmode.disarm("check") if toolmode.armed() is not None else None
            settle()

    section("Pattern card", pattern_card)

    # ---- BUG-4104 + BUG-4117 (Mirror keep-open, camera after undo) ----
    def mirror():
        from Gui.commands import invoke
        from Gui import preview

        box = body_box("MirrorBox", 20, 10, 5, at=V(5, 0, 0))
        sheet = resolve(invoke("DRAWING.NEW_SHEET", name="Sheet")).created[0].identifier
        wait_idle()
        Gui.activeDocument().getObject(sheet).doubleClicked()
        pump(1500)
        current = Gui.activeDocument().activeView()
        check(not hasattr(current, "getSceneGraph"), "fixture: the Drawing page is the current view",
              type(current).__name__)
        check(preview.scene_root(Gui) is not None, "BUG-4104: the preview finds the document's 3D scene")
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, box.Name)
        settle()
        Gui.runCommand("FoamCAD_Mirror")
        settle(40)
        dock = options()
        check(dock is not None and dock._foamcad_tool_id == "Mirror", "Mirror opened its panel")
        if dock is None:
            return
        keep_open(dock, True)
        before, count = doc.UndoCount, len(status)
        resolve(dock._foamcad_apply())
        wait_idle()
        pump(1500)
        said = " | ".join(status[count:])
        check(doc.UndoCount == before + 1, "BUG-4104: Mirror Done with the page current commits one undo step",
              "undo %d -> %d; %s" % (before, doc.UndoCount, said[:300]))
        check("getSceneGraph" not in said and "could not be displayed" not in said,
              "BUG-4104: no preview-display refusal", said[:300])
        after = options()
        check(after is not None and after._foamcad_tool_id == "Mirror",
              "BUG-4117: Mirror stays open after Done (Keep tool open)",
              after._foamcad_tool_id if after is not None else "closed")
        close_tool()
        views = Gui.activeDocument().mdiViewsOfType("Gui::View3DInventor")
        view = views[0]
        Gui.activeDocument().setActiveView(view) if hasattr(Gui.activeDocument(), "setActiveView") else None
        pump(500)
        def pose():
            cam = view.getCameraNode()
            heights = [getattr(cam, "height", None), getattr(cam, "heightAngle", None)]
            size = next((h.getValue() for h in heights if h is not None), 0.0)
            return (cam.position.getValue().getValue(), cam.orientation.getValue().getValue(), size)

        before_pose = pose()
        doc.undo()
        pump(1500)
        after_pose = pose()
        moved = max(abs(a - b) for a, b in zip(before_pose[0] + before_pose[1] + (before_pose[2],),
                                               after_pose[0] + after_pose[1] + (after_pose[2],)))
        # the clipping planes follow the scene's size on their own; the camera's place, turn and zoom must not
        check(moved < 1e-4, "BUG-4117: Undo leaves the camera where it was", "%s -> %s" % (before_pose, after_pose))

    section("Mirror", mirror)

    # ---- BUG-4106: Shell commit, kept open ----
    def shell():
        box = body_box("ShellBox", 30, 20, 10, at=V(0, 40, 0))
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, box.Name, "Face6")
        settle()
        Gui.runCommand("FoamCAD_Shell")
        settle(40)
        dock = options()
        check(dock is not None and dock._foamcad_tool_id == "Shell", "Shell opened its panel")
        if dock is None:
            return
        keep_open(dock, True)
        before = doc.UndoCount
        resolve(dock._foamcad_apply())
        wait_idle()
        pump(2000)
        check(doc.UndoCount == before + 1, "Shell committed", "undo %d -> %d" % (before, doc.UndoCount))
        after = options()
        text = panel_text(after) if after is not None else ""
        check("Not applied" not in text, "BUG-4106: no 'Not applied' in the kept-open panel", text[:400])

        # BUG-4117: a failed Shell (wall thicker than the body) said "unchanged" once, no "rolled back"/Preview#
        close_tool()
        target = [o for o in doc.Objects if o.Visibility and o.isDerivedFrom("Part::Feature")][-1]
        Gui.Selection.addSelection(doc.Name, target.Name, "Face1")
        settle()
        Gui.runCommand("FoamCAD_Shell")
        settle(40)
        dock = options()
        if dock is None:
            check(False, "Shell reopened for the failing case")
            return
        keep_open(dock, False)
        field = dock._foamcad_fields.get("thickness")
        if field is not None:
            field[0].setValue(500.0)
        count = len(status)
        resolve(dock._foamcad_apply())
        wait_idle()
        pump(1500)
        said = " | ".join(status[count:]) + " | " + (panel_text(options()) if options() is not None else "")
        print("failed Shell said: %s" % said[:600])
        check("rolled back" not in said.lower() and "ROLLED_BACK" not in said, "BUG-4117: no 'rolled back' wording")
        check("Preview#" not in said, "BUG-4117: no preview document name")
        check(said.lower().count("the model is unchanged") <= 1, "BUG-4117: 'The model is unchanged' at most once")

    section("Shell", shell)

    # ---- BUG-4107: Inspect follows edge and vertex picks with no notifier ----
    def inspect():
        from Gui import panel_query, notices

        box = body_box("InspectBox", 10, 10, 10, at=V(0, 80, 0))
        panel_query.show_query_panel("QUERY.GEOMETRY_PROPERTIES")
        pump(800)
        dock = window.findChild(QtWidgets.QDockWidget, panel_query.DOCK_NAME)
        follow = window.findChild(QtWidgets.QCheckBox, "FoamCADInspectFollow")
        check(dock is not None and follow is not None and follow.isChecked(), "Inspect is open, following")
        warned = len(heard)
        for sub in ("Edge1", "Vertex1", "Edge5"):
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, box.Name, sub)
            pump(1200)
        new = notices_since(warned)
        check(not any("GEOMETRY_PROPERTIES" in t or "not_found" in t or "not found" in t.lower() for t in new),
              "BUG-4107: no notifier for edge/vertex picks", str(new)[:400])
        shown = " | ".join(w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.text()) if dock else ""
        check("length 10.000 mm" in shown or "Edge5" in shown, "BUG-4107: the edge is measured in the dock",
              shown[:400])
        dock.hide()

    section("Inspect", inspect)

    # ---- BUG-4108: Thicken stays open ----
    def thicken():
        sheet = doc.addObject("Part::Feature", "Surface")
        sheet.Shape = Part.makePlane(20, 20, V(0, 120, 0))
        doc.recompute()
        settle()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, sheet.Name, "Face1")
        settle()
        Gui.runCommand("FoamCAD_SurfaceThicken")
        settle(40)
        dock = options()
        check(dock is not None and dock._foamcad_tool_id == "SurfaceThicken", "Thicken opened its panel",
              dock._foamcad_tool_id if dock is not None else "none")
        if dock is None:
            return
        keep_open(dock, True)
        from Gui import toolmode as _tm
        trail = []
        real = {n: getattr(_tm, n) for n in ("arm", "disarm", "mode_for_command")}

        def spy(n):
            def call(*a, **k):
                out = real[n](*a, **k)
                where = " < ".join("%s:%d" % (f.name, f.lineno) for f in traceback.extract_stack(limit=6)[:-1][::-1])
                trail.append("%s(%s) -> %s  [%s]" % (n, getattr(a[0], "tool_id", a[0]) if a else "",
                                                     getattr(out, "tool_id", out), where))
                return out
            return call

        for n in real:
            setattr(_tm, n, spy(n))
        before = doc.UndoCount
        try:
            resolve(dock._foamcad_apply())
            wait_idle()
            pump(2000)
        finally:
            for n, f in real.items():
                setattr(_tm, n, f)
        print("thicken trail:" + "".join(chr(10) + "  " + t for t in trail))
        check(doc.UndoCount == before + 1, "Thicken committed", "undo %d -> %d" % (before, doc.UndoCount))
        from Gui import toolmode
        after = options()
        armed = toolmode.armed()
        print("thicken after commit: panel %s, armed %s" % (getattr(after, "_foamcad_tool_id", None),
                                                           getattr(armed, "tool_id", armed)))
        check(after is not None and armed is not None,
              "BUG-4108: Thicken stays open after Done with Keep tool open (back to targeting)",
              "%s / %s" % (getattr(after, "_foamcad_tool_id", "closed"), getattr(armed, "tool_id", armed)))
        close_tool()

    section("Thicken", thicken)

    # ---- BUG-4113: Horizontal on a vertical line ----
    def horizontal():
        import Sketcher

        sketch = doc.addObject("Sketcher::SketchObject", "HorSketch")
        sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(0, 20, 0)), False)
        sketch.addConstraint(Sketcher.Constraint("Vertical", 0))
        doc.recompute()
        Gui.activeDocument().setEdit(sketch.Name)
        pump(1000)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, sketch.Name, "Edge1")
        settle()
        print("horizontal selection: %s" % [(s.ObjectName, s.SubElementNames) for s in Gui.Selection.getSelectionEx()])
        from Gui import notices

        # BUG-4135/4943: the refusal is said in FoamCAD's prompt zone and Notices, not as a status-bar message
        count, constraints = len(notices.NOTICES.items), sketch.ConstraintCount
        Gui.runCommand("Sketcher_ConstrainHorizontal", 0)
        pump(800)
        said = " | ".join(n.text for n in notices.NOTICES.items[count:])
        check(sketch.ConstraintCount == constraints, "Horizontal on the vertical line adds no constraint")
        print("horizontal said: %r, status now %r" % (said, window.statusBar().currentMessage()))
        check("vertical" in said.lower(), "BUG-4113: the prompt zone says why", said[:300])
        Gui.activeDocument().resetEdit()
        pump(800)

    section("Horizontal", horizontal)

    # ---- BUG-4116: autosave hold-off message expires ----
    def autosave_message():
        from Gui import autosave

        autosave._set_state("drag")
        settle()
        shown = window.statusBar().currentMessage()
        check("mouse drag" in shown, "fixture: the hold-off message is shown", shown)
        pump(3 * autosave._RETRY_MS + 1500)
        left = window.statusBar().currentMessage()
        check("mouse drag" not in left, "BUG-4116: the hold-off message expires on its own", left)
        autosave._clear_state()

    section("Autosave", autosave_message)

    def tree_menu_on(label):
        """The visible rows of the model tree's right-click menu on the row *label* (empty: no tree or no menu)."""
        trees = [t for t in window.findChildren(QtWidgets.QTreeWidget) if t.inherits("Gui::TreeWidget")
                 and t.isVisible()]
        check(bool(trees), "fixture: the model tree is shown")
        if not trees:
            return []
        print("trees: %s" % [(t.objectName(), len(t.selectedItems())) for t in trees])
        tree = next((t for t in trees if t.selectedItems()), trees[0])
        items = [i for i in tree.selectedItems()]
        if not items:  # select it as a click in the tree does
            found = [i for t in trees for i in t.findItems(label, QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive)]
            print("tree rows named %s: %d" % (label, len(found)))
            if found:
                tree = found[0].treeWidget()
                tree.scrollToItem(found[0])
                tree.setCurrentItem(found[0])
                settle(20)
                items = list(tree.selectedItems())
                print("tree selection now %s; Gui selection %s" % (
                    [i.text(0) for i in items], [(s.ObjectName, s.SubElementNames) for s in Gui.Selection.getSelectionEx()]))
        check(bool(items), "fixture: %s is selected in the tree" % label, str([i.text(0) for i in items]))
        rect = tree.visualItemRect(items[0]) if items else QtCore.QRect(10, 10, 10, 10)
        seen = []

        poll = QtCore.QTimer()
        poll.setInterval(50)
        polled = [0]

        def read_menu():
            polled[0] += 1
            menu = QtWidgets.QApplication.activePopupWidget()
            if menu is None:
                menu = next((w for w in _qt_live.top_level_widgets()
                             if isinstance(w, QtWidgets.QMenu) and w.isVisible()), None)
            if menu is None:
                if polled[0] > 80:
                    poll.stop()
                return
            poll.stop()
            pump(300)  # the menu's own Show filter (tidy_tree_menu) has run
            for action in menu.actions():
                if not action.isSeparator() and action.isVisible():
                    seen.append((action.objectName(), action.text(), action.isEnabled()))
            menu.close()

        poll.timeout.connect(read_menu)
        poll.start()
        tree.setFocus()
        point = rect.center()
        print("context point %s, item there %s" % (point, getattr(tree.itemAt(point), "text", lambda _c: None)(0)))
        event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, point, tree.viewport().mapToGlobal(point))
        QtWidgets.QApplication.sendEvent(tree.viewport(), event)
        deadline = time.monotonic() + 5
        while poll.isActive() and time.monotonic() < deadline:
            pump(50)
        poll.stop()
        print("menu polls: %d" % polled[0])
        print("tree menu: %s" % seen)
        return seen

    # ---- BUG-4120: Open Part in the model tree's menu ----
    def tree_menu():
        folder = tempfile.mkdtemp(prefix="p27ar-")
        part_doc = FoamApp.newDocument("ARPart")
        part_body = part_doc.addObject("App::Part", "Body")
        solid = part_doc.addObject("Part::Feature", "Solid")
        solid.Shape = Part.makeBox(10, 10, 10)
        part_body.addObject(solid)
        part_doc.recompute()
        part_doc.saveAs(os.path.join(folder, "ARPart.foamcad"))
        asm = FoamApp.newDocument("ARAsm")
        asm.saveAs(os.path.join(folder, "ARAsm.foamcad"))
        container = asm.addObject("App::Part", "Asm")
        hinge = asm.addObject("App::Link", "Hinge")
        hinge.LinkedObject = part_body
        container.addObject(hinge)
        asm.recompute()
        asm.save()
        FoamApp.setActiveDocument(asm.Name)
        Gui.setActiveDocument(asm.Name)
        settle()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(asm.Name, "Asm", "Hinge.")
        settle(40)
        seen = tree_menu_on("Hinge")
        row = [s for s in seen if s[0] == "FoamCAD_OpenPart" or s[1].replace("&", "") == "Open Part"]
        check(bool(row), "BUG-4120: the tree menu on a component offers Open Part", str(seen)[:600])
        check(bool(row) and row[0][2], "BUG-4120: and it is enabled for the component")
        FoamApp.closeDocument(asm.Name)
        FoamApp.closeDocument(part_doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        settle()

    section("Tree menu", tree_menu)

    # ---- BUG-4110: stepped agent open and the camera fit budget ----
    def agent_open():
        from foamcad.agent.app_endpoint import AppEndpoint
        from Gui.agent_session import _GuiAppHost, _QtOwnerDispatcher, _apply_camera

        if not os.path.isfile(MAVIC):
            check(False, "fixture: the Mavic3 copy exists", MAVIC)
            return
        folder = tempfile.mkdtemp(prefix="p27ar-open-")
        path = os.path.join(folder, "ARMavic.foamcad")
        shutil.copyfile(MAVIC, path)
        DIAG = os.path.join(os.environ.get("APPDATA", ""), "FoamCAD", "v1-0", "Diagnostics")
        dumps_before = set(os.listdir(DIAG)) if os.path.isdir(DIAG) else set()
        endpoint = AppEndpoint(_GuiAppHost(), _QtOwnerDispatcher().call)
        reply = {}
        worker = threading.Thread(target=lambda: reply.update(r=endpoint.handle_message(
            {"type": "app", "method": "open", "args": {"path": path}})))
        ticks = []
        timer = QtCore.QTimer()
        timer.setInterval(50)
        timer.timeout.connect(lambda: ticks.append(time.monotonic()))
        timer.start()
        started = time.monotonic()
        worker.start()
        while worker.is_alive() and time.monotonic() - started < 300:
            app.processEvents(QtCore.QEventLoop.AllEvents, 20)
        timer.stop()
        took = time.monotonic() - started
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        longest = max(gaps) if gaps else took
        result = reply.get("r") or {}
        print("agent open: %.1f s, %d ticks, longest gap %.2f s, reply %s" % (took, len(ticks), longest,
                                                                             str(result)[:300]))
        check(result.get("ok") is True, "BUG-4110: the agent open answered ok", str(result)[:300])
        from Gui import stall_monitor
        dumps = [] if not os.path.isdir(DIAG) else [f for f in os.listdir(DIAG) if f.startswith("hang-%d-" % os.getpid()) and f not in dumps_before]
        # the reported fault: the open froze the window long enough to write hang dumps (5 s); a stepped open's
        # longest single restore slice is reported, not hidden
        check(longest < stall_monitor.HANG_DUMP_S and not dumps,
              "BUG-4110: the window kept answering while the file opened (no gap reaches the hang-dump time)",
              "longest %.2f s over %.1f s; new hang dumps %s" % (longest, took, dumps))
        name = (result.get("result") or {}).get("document")
        opened = FoamApp.getDocument(name) if name else None
        check(opened is not None and len(opened.Objects) > 0, "BUG-4110: the document is open with its objects",
              str(len(opened.Objects) if opened else None))
        if opened is None:
            return
        wait_idle()
        pump(3000)
        view = Gui.getDocument(name).mdiViewsOfType("Gui::View3DInventor")[0]
        t0 = time.monotonic()
        _apply_camera(view, opened, {"view": "current", "fit": True}, 1.5)
        fit = time.monotonic() - t0
        check(fit < 3.0, "BUG-4110: a camera fit over every visible object stays within the shared budget",
              "%.2f s" % fit)
        FoamApp.closeDocument(name)
        settle()

    section("Agent open", agent_open)

    # ---- BUG-4119 (fixture only): the repaired A1 copy solves without the broken-link notice ----
    def a1_fixture():
        from Gui import notices

        source = r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w4-assembly-b"
        repair = r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\fix-AR\repair_a1_fixture.py"
        folder = tempfile.mkdtemp(prefix="p27ar-a1-")
        for name in os.listdir(source):
            if name.endswith(".foamcad"):
                shutil.copyfile(os.path.join(source, name), os.path.join(folder, name))
        os.environ["A1DIR"] = folder
        exec(compile(open(repair, encoding="utf-8").read(), repair, "exec"), {"__name__": "repair"})
        for name in list(FoamApp.listDocuments()):
            if FoamApp.getDocument(name).FileName.startswith(folder.replace("\\", "/")):
                FoamApp.closeDocument(name)
        settle()
        before = len(heard)
        asm = FoamApp.openDocument(os.path.join(folder, "A1.foamcad"))
        Gui.setActiveDocument(asm.Name)
        pump(1500)
        Gui.runCommand("FoamCAD_AssemblySolve")
        wait_idle()
        pump(2000)
        new = notices_since(before)
        joint = asm.getObject("J1_flange_flip")
        check("Invalid" not in (joint.State or []), "BUG-4119: J1_flange_flip resolves in the repaired A1",
              "%s %s" % (list(joint.Reference2[1]), joint.State))
        check(not any("Broken link" in t for t in new), "BUG-4119: no 'Broken link' notice on solve", str(new)[:400])
        # BUG-4120 on the replay's own assembly: the A1 component Hinge in the Structure tree
        Gui.Selection.clearSelection()
        settle()
        seen = tree_menu_on("Hinge")
        row = [s for s in seen if s[0] == "FoamCAD_OpenPart" or s[1].replace("&", "") == "Open Part"]
        check(bool(row) and row[0][2], "BUG-4120: A1's Hinge offers an enabled Open Part in the tree menu",
              str(seen)[:600])
        for name in list(FoamApp.listDocuments()):
            if FoamApp.getDocument(name).FileName.startswith(folder.replace("\\", "/")):
                FoamApp.closeDocument(name)
        settle()

    section("A1 fixture", a1_fixture)

    FoamApp.closeDocument(doc.Name)
    settle()
    print("RESULT: %d passed, %d failed" % (PASS, FAIL))
    sys.stdout.flush()


main()
