# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W2 N9-14b, the sketch family against the section 8.1 contract.

Real QTest input only: ribbon button clicks, canvas clicks/moves, keystrokes. Each scenario is isolated, so one
red scenario does not hide the rest. Rows: entry both ways (select-first and command-first), targeting, validation,
preview/commit, cancel (Esc order), repeat, undo/redo, reopen.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path

# gui_evidence: w4_h9_foreground's Alt tap is a real key press (open-190 D-R2-2: S4/S5 need FoamCAD in front)
GUI_EVIDENCE_REAL_KEYS = True


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
              flush=True)

    import w4_h9_foreground as foreground  # open-190 D-R2-2
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    V = FoamApp.Vector

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def dock():
        d = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return d if d is not None and d.isVisible() else None

    def canvas_widget():
        # BUG-5002: the active document's view, not the first canvas of the window (a document may be left open)
        return FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()

    def ribbon_button(command):
        name = "FoamCADRibbon_" + command
        for w in window.findChildren(QtWidgets.QToolButton, name):
            if w.isVisible():
                return w
        tabs = getattr(__import__("Gui.ribbon", fromlist=["x"])._SHELL[0], "_foamcad_tabs", None)
        if tabs is not None:
            for i in range(tabs.count()):
                tabs.setCurrentIndex(i)
                settle(150)
                for w in window.findChildren(QtWidgets.QToolButton, name):
                    if w.isVisible():
                        return w
        return None

    def click_ribbon(command, double=False):
        button = ribbon_button(command)
        if button is None:
            # PLAN-021 A3-02: a tool in a button's drop-down menu (Polyline under Line)
            action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + command)
            if action is None:
                check("ribbon button %s is reachable" % command, False)
                return False
            action.trigger()
            settle(500)
            return True
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        if double:  # QTest sends the second press only: the first click, which starts the tool, comes before it
            QtTest.QTest.mouseDClick(button, Q.LeftButton)
        settle(500)
        return True

    view_ref = {}

    def screen_point(world):
        view = view_ref["view"]
        canvas = canvas_widget()
        cx, cy = view.getPointOnScreen(world)
        ratio = canvas.devicePixelRatioF()
        return QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))

    def view_pointer(action, world, button="left"):
        """BUG-3278: *action* at *world* on the active 3D view by the MCP input_pointer route (input_tools._pointer:
        events sent to the view's viewport). QTest.mouseMove moved the desktop cursor and left the hover to the
        platform: with another window over that screen point (other sessions on the machine) the viewport saw no
        move, the sketch had no preselection, and the click that followed selected nothing."""
        from Gui import input_tools
        sequence = input_tools._pointer(FoamApp.ActiveDocument,
                                        {"action": action, "button": button, "point": [world.x, world.y, world.z]})
        end = time.time() + 10.0
        while not sequence._done.is_set() and time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        if sequence.error or sequence.failure:
            print("diag view_pointer %s: %s %s" % (action, sequence.error, sequence.failure), flush=True)

    def canvas_click(world, button=Q.LeftButton):
        view_pointer("move", world)
        settle(120)
        view_pointer("click", world, "right" if button == Q.RightButton else "left")
        settle(250)

    def canvas_move(world):
        view_pointer("move", world)
        settle(150)

    def key(k, mod=Q.NoModifier, widget=None):
        target = widget or QtWidgets.QApplication.focusWidget() or canvas_widget()
        QtTest.QTest.keyClick(target, k, mod)
        settle(350)

    def view_keys(doc, chord):
        """BUG-3233: *chord* on the 3D view by the MCP input_keys route (input_tools._keys, target "view": the
        window activated and the view's viewport the receiver), as bug3172_sketch_ctrl_z_p24_gui_check drives it;
        QTest keys to a main window with no focus widget reached no shortcut."""
        from Gui import input_tools
        sequence = input_tools._keys(doc, {"keys": [chord], "target": "view"})
        end = time.time() + 10.0
        while not sequence._done.is_set() and time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        if sequence.error or sequence.failure:
            print("diag view_keys %s: %s %s" % (chord, sequence.error, sequence.failure), flush=True)

    def in_edit(doc):
        return FoamGui.getDocument(doc.Name).getInEdit() is not None

    def sketch_of(doc, names_before):
        return [o for o in doc.Objects if o.TypeId == "Sketcher::SketchObject" and o.Name not in names_before]

    def to_world(sk, x, y):
        return sk.getGlobalPlacement().multVec(V(x, y, 0))

    def leave(doc):
        d = dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
            settle(200)
        gd = FoamGui.getDocument(doc.Name)
        if gd.getInEdit() is not None:
            button = ribbon_button("Sketcher_LeaveSketch")
            if button is not None and button.isEnabled():
                QtTest.QTest.mouseClick(button, Q.LeftButton)
                settle(900)
        for _ in range(2):
            if gd.getInEdit() is None:
                break
            print("diag leave: ribbon Leave Sketch did not leave; resetEdit fallback", flush=True)
            try:
                gd.resetEdit()
            except Exception as exc:  # noqa: BLE001
                print("diag leave: resetEdit raised %r" % (exc,), flush=True)
                break
            settle(500)

    def scenario(name, fn):
        print("--- scenario %s" % name, flush=True)
        try:
            fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("%s: scenario ran without exception" % name, False)

    def dismiss_startup_dialogs():
        # The non-modal startup RecoveryDialog (pending autosave from earlier crashed runs) sits over the canvas;
        # it is environment, not product, so close it like a user pressing Later.
        for w in _qt_live.top_level_widgets():
            if w.isVisible() and w.metaObject().className() == "RecoveryDialog":
                w.close()
        settle(200)

    def fresh(name, box=True):
        dismiss_startup_dialogs()
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        session(doc)
        install_history().reconcile(doc, name)
        view_ref["view"] = view
        if box:
            mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
            _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(40), width=mm(40), height=mm(20)))
        view.fitAll()
        settle(700)
        dismiss_startup_dialogs()
        return doc

    OUT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w2_family_sketch_gui_check")

    def snap(tag):
        try:
            import os
            os.makedirs(OUT, exist_ok=True)
            view_ref["view"].saveImage("%s/%s.png" % (OUT, tag), 900, 650)
        except Exception as exc:  # noqa: BLE001
            print("snap %s failed: %s" % (tag, exc), flush=True)

    def diag(tag, doc=None, sk=None):
        dialogs = [(w.metaObject().className(), w.windowTitle()) for w in _qt_live.top_level_widgets()
                   if w.isVisible() and isinstance(w, QtWidgets.QDialog)]
        view = view_ref["view"]
        print("diag %s: dialogs=%s focus=%s dir=%s geo=%s inEdit=%s" % (
            tag, dialogs, QtWidgets.QApplication.focusWidget(), tuple(view.getViewDirection()),
            len(sk.Geometry) if sk is not None else None, in_edit(doc) if doc is not None else None), flush=True)

    def scale_probe(tag, sk):
        pa, pb = screen_point(to_world(sk, 0, 0)), screen_point(to_world(sk, 10, 0))
        print("scale %s: origin %s, 10 mm = %d px" % (tag, pa, pb.x() - pa.x()), flush=True)

    def frame_view(width_mm=140.0):
        """Zoom the (orthographic or perspective) sketch camera so ~width_mm is on screen, like a user zooming."""
        view = view_ref["view"]
        cam = view.getCameraNode()
        if hasattr(cam, "height"):
            cam.height.setValue(width_mm * 0.6)
        else:
            pos = cam.position.getValue()
            cam.position.setValue(pos[0], pos[1], width_mm)
        settle(400)

    docs = []

    # ------------------------------------------------------------------ S1 command-first entry, typed offset
    def s1():
        doc = fresh("w2sk_s1", box=False)
        docs.append(doc.Name)
        FoamGui.Selection.clearSelection()
        before = {o.Name for o in doc.Objects}
        undo = doc.UndoCount
        click_ribbon("FoamCAD_CreateSketch")
        d = dock()
        check("S1 command-first: New Sketch with nothing selected opens a task panel", d is not None)
        if d is None:
            return
        fields = d._foamcad_fields
        check("S1 the panel has Support and Offset fields", "plane" in fields and "offset" in fields,
              str(sorted(fields)))
        off = fields["offset"][0]
        editor = off.lineEdit()
        QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
        settle(150)
        QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(editor, "7")
        settle(400)
        check("S1 typed offset is kept (%r)" % off.value(), abs(off.value() - 7.0) < 1e-9)
        key(Q.Key_Return, widget=editor)
        settle(1200)
        new = sketch_of(doc, before)
        check("S1 Enter creates one sketch (%s)" % [o.Name for o in new], len(new) == 1)
        check("S1 Enter is one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
        if new:
            check("S1 sketch plane offset is applied",
                  max(abs(new[0].getGlobalPlacement().Base.x), abs(new[0].getGlobalPlacement().Base.y),
                      abs(new[0].getGlobalPlacement().Base.z)) > 6.9,
                  str(new[0].getGlobalPlacement().Base))
        check("S1 the sketch opens for drawing", in_edit(doc))
        # A-D3: PLAN-021 A3-05 arms Line in the new sketch, whose card may take the Options dock; the Create
        # Sketch card itself (the one with Support/Offset) must be gone.
        card = dock()
        check("S1 the Create Sketch card closes after Enter (%s)" % (card.windowTitle() if card else None),
              card is None or "plane" not in (getattr(card, "_foamcad_fields", None) or {}))
        # A-D3: PLAN-021 A3-04: Esc never leaves a sketch; the first Esc drops the armed Line tool, the sketch stays
        # open. Leaving it (Leave Sketch) with nothing drawn leaves no empty sketch behind.
        key(Q.Key_Escape, widget=canvas_widget())
        settle(1200)
        check("S1 Esc drops the armed tool and keeps the new sketch open (A3-04; inEdit=%s)" % in_edit(doc),
              in_edit(doc))
        leave(doc)
        settle(1200)
        check("S1 leaving the empty sketch leaves no empty sketch behind (%s)" % [o.Name for o in doc.Objects],
              not [o for o in doc.Objects if o.TypeId == "Sketcher::SketchObject" and not o.GeometryCount])

    # ------------------------------------------------------------------ S2 select-first entry on a face
    def s2():
        doc = fresh("w2sk_s2")
        docs.append(doc.Name)
        box = next(o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids)
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)
        face = box.Shape.Faces[top - 1]
        FoamGui.Selection.clearSelection()
        settle(150)
        diag("S2 before click", doc)
        print("diag S2 point %s canvas %s all=%s" % (screen_point(face.CenterOfMass), canvas_widget().size(), [
            (w.size().width(), w.size().height()) for w in window.findChildren(QtWidgets.QWidget)
            if w.isVisible() and w.inherits("QOpenGLWidget")]), flush=True)
        snap("s2_before")
        canvas_click(face.CenterOfMass)
        snap("s2_after")
        sel = FoamGui.Selection.getSelectionEx()
        check("S2 a real canvas click selects the top face", bool(sel) and bool(sel[0].SubElementNames),
              str([(s.ObjectName, s.SubElementNames) for s in sel]))
        before = {o.Name for o in doc.Objects}
        undo = doc.UndoCount
        click_ribbon("FoamCAD_CreateSketch")
        settle(800)
        new = sketch_of(doc, before)
        check("S2 select-first: one ribbon click makes a face sketch (%s)" % [o.Name for o in new], len(new) == 1)
        if new:
            z = new[0].getGlobalPlacement().Base.z
            check("S2 the sketch is on the picked face (z=%.3f)" % z, abs(z - face.CenterOfMass.z) < 1e-6)
            check("S2 the sketch is attached", bool(new[0].AttachmentSupport))
        check("S2 one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
        check("S2 the sketch is open for drawing", in_edit(doc))
        leave(doc)

    # ------------------------------------------------------------------ S3 command-first, then pick the face
    def s3():
        doc = fresh("w2sk_s3")
        docs.append(doc.Name)
        box = next(o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids)
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)
        face = box.Shape.Faces[top - 1]
        FoamGui.Selection.clearSelection()
        settle(150)
        before = {o.Name for o in doc.Objects}
        click_ribbon("FoamCAD_CreateSketch")
        d = dock()
        check("S3 command-first: New Sketch with nothing selected opens the panel", d is not None)
        canvas_click(face.CenterOfMass)
        settle(800)
        new = sketch_of(doc, before)
        d = dock()
        support_text = ""
        if d is not None and "plane" in d._foamcad_fields:
            w = d._foamcad_fields["plane"][0]
            support_text = w.currentText() if hasattr(w, "currentText") else str(w)
        if d is not None and "face" in d._foamcad_fields:  # A-D3: PLAN-021 A3-05 "Or pick a face" field, armed
            w = d._foamcad_fields["face"][0]
            support_text += " | face=" + (w.text() if hasattr(w, "text") else str(w))
        # contract: preselect-then-command == command-then-select. Either the face became the support (panel
        # shows it) or the sketch was created on it.
        face_taken = bool(new) or "ace" in support_text
        check("S3 picking a face after the command targets it (sketches=%s, support=%r)"
              % ([o.Name for o in new], support_text), face_taken)
        leave(doc)

    # ------------------------------------------------------------------ S3b diagnostic: proposed RETARGET entry
    def s3b():
        from Gui import commands as C

        inst = C._REGISTERED_COMMANDS["FoamCAD_CreateSketch"]
        original = inst.Activated
        inst.Activated = C._records_opening("FoamCAD_CreateSketch", original)
        try:
            doc = fresh("w2sk_s3b")
            docs.append(doc.Name)
            box = next(o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids)
            face = next(f for f in box.Shape.Faces if f.normalAt(0, 0).z > 0.9)
            FoamGui.Selection.clearSelection()
            settle(150)
            before = {o.Name for o in doc.Objects}
            click_ribbon("FoamCAD_CreateSketch")
            canvas_click(face.CenterOfMass)
            settle(1500)
            new = sketch_of(doc, before)
            print("DIAG S3b (not counted): with FoamCAD_CreateSketch retargeting, a face pick after the command "
                  "makes sketches=%s inEdit=%s" % ([o.Name for o in new], in_edit(doc)), flush=True)
            leave(doc)
        finally:
            inst.Activated = original

    # ------------------------------------------------------------------ S4 draw tools with real canvas input
    def s4():
        in_front, front_state = foreground.bring_to_front(window)   # open-190 D-R2-2
        print("diag S4 foreground: %s %s" % (in_front, front_state), flush=True)
        doc = fresh("w2sk_s4", box=False)
        docs.append(doc.Name)
        FoamGui.Selection.clearSelection()
        before = {o.Name for o in doc.Objects}
        click_ribbon("FoamCAD_CreateSketch")
        d = dock()
        for _ in range(20):  # W6-C: the panel can take a turn or two after S3b's document closed
            if d is not None and getattr(d, "_foamcad_fields", None):
                break
            settle(150)
            d = dock()
        if d is not None and getattr(d, "_foamcad_fields", None):
            # W6-C: Return in the Offset editor, focused by a click as in S1 (the first field in the dict can be
            # the face or plane box, where a Return sent with no focus committed nothing in 2 of 9 runs)
            editor = d._foamcad_fields["offset"][0].lineEdit()
            QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
            settle(150)
            key(Q.Key_Return, widget=editor)
            settle(1200)
            if not sketch_of(doc, before):
                # BUG-4162: the Offset is an untouched default, which D5 applies only on a second Enter
                key(Q.Key_Return, widget=editor)
                settle(1200)
        new = sketch_of(doc, before)
        if not (new and in_edit(doc)):
            print("diag S4 open: dock=%s tool=%r sketches=%s inEdit=%s focus=%r" % (
                d is not None, getattr(d, "_foamcad_tool_id", None), [o.Name for o in new], in_edit(doc),
                QtWidgets.QApplication.focusWidget()), flush=True)
        check("S4 a sketch is open for drawing", bool(new) and in_edit(doc))
        if not new:
            return
        sk = new[0]
        settle(500)
        frame_view()
        scale_probe("framed", sk)

        # --- Rectangle
        n0, u0 = len(sk.Geometry), doc.UndoCount
        diag("S4 sketch open", doc, sk)
        snap("s4_open")
        click_ribbon("Sketcher_CreateRectangle")
        snap("s4_tool")
        canvas_move(to_world(sk, 5, 5))
        canvas_click(to_world(sk, 5, 5))
        canvas_move(to_world(sk, 20, 15))
        snap("s4_rect_mid")
        canvas_click(to_world(sk, 20, 15))
        settle(500)
        snap("s4_rect_done")
        diag("S4 after rect", doc, sk)
        check("S4 rectangle: two canvas clicks add 4 lines (%d -> %d)" % (n0, len(sk.Geometry)),
              len(sk.Geometry) == n0 + 4)
        scale_probe("after rect", sk)
        check("S4 rectangle: one undo step (%d -> %d)" % (u0, doc.UndoCount), doc.UndoCount == u0 + 1)

        # OD-1 (owner 2026-12-19): a single click on the button gives one rectangle, a double click one after another.
        n1 = len(sk.Geometry)

        def second_rectangle():
            canvas_click(to_world(sk, -20, -15))
            canvas_move(to_world(sk, -8, -5))
            canvas_click(to_world(sk, -8, -5))
            settle(500)

        second_rectangle()
        check("S4 one use: after a single click on the button the tool ends with its rectangle (%d -> %d)"
              % (n1, len(sk.Geometry)), len(sk.Geometry) == n1)
        click_ribbon("Sketcher_CreateRectangle", double=True)
        canvas_click(to_world(sk, -20, 5))
        canvas_move(to_world(sk, -8, 12))
        canvas_click(to_world(sk, -8, 12))
        settle(500)
        check("S4 double click: the first rectangle is drawn (%d -> %d)" % (n1, len(sk.Geometry)),
              len(sk.Geometry) == n1 + 4)
        n1 = len(sk.Geometry)
        second_rectangle()
        check("S4 repeat: the rectangle tool rearms for a second rectangle (%d -> %d)" % (n1, len(sk.Geometry)),
              len(sk.Geometry) == n1 + 4)

        # Esc ends the tool but keeps the geometry
        n2 = len(sk.Geometry)
        key(Q.Key_Escape, widget=canvas_widget())
        check("S4 Esc ends the tool and keeps the committed geometry", len(sk.Geometry) == n2)
        check("S4 the first Esc leaves the sketch open (still drawing session)", in_edit(doc))

        # --- Line: Esc mid-draw cancels the pending segment only
        n3, u3 = len(sk.Geometry), doc.UndoCount
        click_ribbon("Sketcher_CreatePolyline")
        canvas_move(to_world(sk, 30, 0))
        canvas_click(to_world(sk, 30, 0))
        canvas_move(to_world(sk, 30, 12))
        key(Q.Key_Escape, widget=canvas_widget())
        check("S4 line: Esc after only the first point adds nothing (%d -> %d)" % (n3, len(sk.Geometry)),
              len(sk.Geometry) == n3 and doc.UndoCount == u3)

        # Line with two clicks, then right-click ends tool
        click_ribbon("Sketcher_CreatePolyline")
        canvas_click(to_world(sk, 30, -10))
        canvas_move(to_world(sk, 38, -10))
        canvas_click(to_world(sk, 38, -10))
        canvas_move(to_world(sk, 38, -4))
        canvas_click(to_world(sk, 38, -4))
        canvas_click(to_world(sk, 38, -4), button=Q.RightButton)
        settle(400)
        check("S4 line: a 2-segment polyline adds 2 lines (%d -> %d)" % (n3, len(sk.Geometry)),
              len(sk.Geometry) == n3 + 2)

        # --- Circle
        n4, u4 = len(sk.Geometry), doc.UndoCount
        click_ribbon("Sketcher_CreateCircle")
        canvas_click(to_world(sk, 0, 25))
        canvas_move(to_world(sk, 6, 25))
        canvas_click(to_world(sk, 6, 25))
        settle(400)
        scale_probe("after circle", sk)
        check("S4 circle: centre + radius click adds one circle (%d -> %d)" % (n4, len(sk.Geometry)),
              len(sk.Geometry) == n4 + 1)
        check("S4 circle on the Y axis (autoconstraint to the axis): one completed action is one undo step "
              "(BUG-1561) (%d -> %d; %s)" % (u4, doc.UndoCount, doc.UndoNames[:2] if hasattr(doc, "UndoNames")
                                           else "?"), doc.UndoCount == u4 + 1)
        key(Q.Key_Escape, widget=canvas_widget())

        # --- Arc (centre, start, end)
        n5, u5 = len(sk.Geometry), doc.UndoCount
        click_ribbon("Sketcher_CreateArc")
        canvas_click(to_world(sk, -30, 25))
        canvas_move(to_world(sk, -24, 25))
        canvas_click(to_world(sk, -24, 25))
        canvas_move(to_world(sk, -30, 31))
        canvas_click(to_world(sk, -30, 31))
        settle(400)
        scale_probe("after arc", sk)
        check("S4 arc: three clicks add one arc (%d -> %d)" % (n5, len(sk.Geometry)), len(sk.Geometry) == n5 + 1)
        check("S4 arc: one completed action is one undo step (%d -> %d; %s)" % (
            u5, doc.UndoCount, doc.UndoNames[:2] if hasattr(doc, "UndoNames") else "?"), doc.UndoCount == u5 + 1)
        key(Q.Key_Escape, widget=canvas_widget())

        # --- Undo / redo with real Ctrl+Z / Ctrl+Y, one step each
        n6, u6 = len(sk.Geometry), doc.UndoCount
        print("diag undo: focus=%r undo_names=%s" % (QtWidgets.QApplication.focusWidget(),
              doc.UndoNames[:3] if hasattr(doc, "UndoNames") else None), flush=True)
        view_keys(doc, "Ctrl+Z")  # BUG-3233: the user's route, keys on the view
        settle(1000)
        scale_probe("after undo", sk)
        check("S4 Ctrl+Z removes exactly the last action (arc) (%d -> %d)" % (n6, len(sk.Geometry)),
              len(sk.Geometry) == n6 - 1)
        view_keys(doc, "Ctrl+Y")
        settle(800)
        scale_probe("after redo", sk)
        check("S4 Ctrl+Y restores it (%d)" % len(sk.Geometry), len(sk.Geometry) == n6)

        # --- Dimension: pick a rectangle edge on the canvas, Dimension tool, type the value in the on-view box
        scale_probe("before dimension", sk)
        ud0 = doc.UndoCount
        view_ref["view"].fitAll()
        settle(500)
        scale_probe("after fitAll", sk)
        cn0 = sk.ConstraintCount
        FoamGui.Selection.clearSelection()
        settle(200)
        e0 = sk.Geometry[0]
        mid = e0.value(0.5 * (e0.FirstParameter + e0.LastParameter))
        print("diag dim: line0 %s -> %s mid (%.2f, %.2f) screen %s" % (
            e0.StartPoint, e0.EndPoint, mid.x, mid.y, screen_point(to_world(sk, mid.x, mid.y))), flush=True)
        snap("s4_before_dim")
        target = to_world(sk, mid.x, mid.y)
        canvas_move(target)
        pre = FoamGui.Selection.getPreselection()
        try:
            info = view_ref["view"].getObjectInfo(view_ref["view"].getPointOnScreen(target))
        except Exception as exc:  # noqa: BLE001
            info = "error %r" % (exc,)
        print("diag dim (BUG-3278): preselection after the move %r %r; object under the point %s; dock %s; "
              "focus %r" % (getattr(pre, "ObjectName", None), getattr(pre, "SubElementNames", None), info,
                            getattr(dock(), "_foamcad_tool_id", None) if dock() is not None else None,
                            QtWidgets.QApplication.focusWidget()), flush=True)
        canvas_click(target)
        snap("s4_dim_picked")
        sel = FoamGui.Selection.getSelectionEx()
        picked = [n for s_ in sel for n in s_.SubElementNames]
        check("S4 dimension: a canvas click selects a sketch edge (%s)" % picked, bool(picked))
        click_ribbon("Sketcher_Dimension")
        settle(800)
        snap("s4_dim_tool")
        diag("S4 dimension tool", doc, sk)
        check("S4 dimension: the Dimension tool on a picked edge adds one constraint (%d -> %d)"
              % (cn0, sk.ConstraintCount), sk.ConstraintCount == cn0 + 1)
        check("S4 dimension: it is one undo step (%d -> %d)" % (ud0, doc.UndoCount), doc.UndoCount == ud0 + 1)
        if sk.ConstraintCount == cn0 + 1:
            c = sk.Constraints[-1]
            check("S4 dimension takes the measured length (%s %.3f vs %.3f)" % (c.Type, c.Value, e0.length()),
                  abs(c.Value - e0.length()) < 0.05)
        key(Q.Key_Escape, widget=canvas_widget())
        print("diag after dimension Esc: inEdit=%s focus=%r" % (in_edit(doc), QtWidgets.QApplication.focusWidget()),
              flush=True)

        # --- reopen: leave, Edit Sketch again, then save, close, reopen the file and edit again
        total = len(sk.Geometry)
        ccount = sk.ConstraintCount
        sk_name = sk.Name
        leave(doc)
        check("S4 leaving the sketch keeps all geometry (%d)" % len(sk.Geometry), len(sk.Geometry) == total)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, sk.Name)
        settle(200)
        click_ribbon("Sketcher_EditSketch")
        settle(800)
        check("S4 reopen: Edit Sketch re-enters the draw session", in_edit(doc))
        check("S4 reopen: geometry unchanged (%d)" % len(sk.Geometry), len(sk.Geometry) == total)
        leave(doc)
        path = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w2_family_sketch_gui_check-w2sk_s4.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        docs.remove("w2sk_s4")
        settle(500)
        doc2 = FoamApp.openDocument(path)
        docs.append(doc2.Name)
        FoamApp.setActiveDocument(doc2.Name)
        FoamGui.setActiveDocument(doc2.Name)
        view_ref["view"] = FoamGui.activeDocument().activeView()
        settle(800)
        sk2 = doc2.getObject(sk_name)
        check("S4 saved file reopens with the sketch (%d geometry, %d constraints)" % (
            len(sk2.Geometry), sk2.ConstraintCount), len(sk2.Geometry) == total and sk2.ConstraintCount == ccount)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc2.Name, sk2.Name)
        settle(200)
        # A-D3: the stock action update (150 ms timer, one tick skipped after a document load) enables Edit Sketch
        # a moment after the selection; a click on the still-disabled button did nothing. A user clicks an enabled one.
        waited = time.perf_counter()
        while not getattr(ribbon_button("Sketcher_EditSketch"), "isEnabled", lambda: True)()                 and time.perf_counter() - waited < 3.0:
            settle(50)
        print("diag S4 reopened: Edit Sketch enabled %.0f ms after the 200 ms settle" % (
            (time.perf_counter() - waited) * 1000), flush=True)
        click_ribbon("Sketcher_EditSketch")
        settle(800)
        check("S4 reopened document: Edit Sketch re-enters the draw session", in_edit(doc2))
        leave(doc2)

    # ------------------------------------------------------------------ S5 Esc order in the New Sketch panel
    def s5():
        foreground.bring_to_front(window)   # open-190 D-R2-2
        doc = fresh("w2sk_s5", box=False)
        docs.append(doc.Name)
        FoamGui.Selection.clearSelection()
        before = {o.Name for o in doc.Objects}
        n_obj = len(doc.Objects)
        u0 = doc.UndoCount
        click_ribbon("FoamCAD_CreateSketch")
        d = dock()
        check("S5 panel opens", d is not None)
        if d is None:
            return
        w = d._foamcad_fields["offset"][0]
        editor = w.lineEdit()
        QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
        QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(editor, "9")
        settle(300)
        check("S5 typed offset 9 is shown (%r)" % w.value(), abs(w.value() - 9.0) < 1e-9)
        # D9 C10 (BUG-3188): one Esc closes the form while it is picking a face too (picking is part of the tool);
        # the typed value is dropped: no sketch, no undo step. The old 2C.1 order (end picking, revert, close) is void.
        key(Q.Key_Escape, widget=editor)
        settle(600)
        check("S5 one Esc closes the panel while it picks, without a sketch or undo step",
              dock() is None and len(doc.Objects) == n_obj and doc.UndoCount == u0 and not sketch_of(doc, before))
        check("S5 Esc did not enter a draw session", not in_edit(doc))

    scenario("S1", s1)
    scenario("S2", s2)
    scenario("S3", s3)
    scenario("S3b", s3b)
    scenario("S4", s4)
    scenario("S5", s5)
    for name in docs:
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001
            pass
    print("W2 FAMILY SKETCH GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_family_sketch_gui_check"):
    sys.exit(main())
