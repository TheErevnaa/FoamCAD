# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared real-input fixture for the PLAN-016 viewport checks (wave V, task 0.2).

Imported by live GUI checks run through ``Distribution/gui_evidence.py``; it is
not a test module itself. It builds one document and gives QTest helpers that
drive the real 3D canvas, so a check exercises the same event path a user does:

* two solids: ``Box`` (20 mm cube) and ``Cyl`` (cylinder), side by side;
* a component ``Comp`` (``App::Part``) holding an ``App::Link`` ``Lnk`` to a
  hidden source box ``Src`` and a plain box ``Inner`` -- the "link path" and
  "owned body" cases of PLAN-016 §3.1/§3.3;
* ``Plate``: a box with a through-hole (a face for "Delete face (heal)");
* ``Fixture.left_click / right_click / ctrl_click / shift_click / right_drag``
  at a face's screen point, and ``Fixture.selection()`` as a read-out.

Usage in a check::

    from viewport_fixture import Fixture, Counter
    fx = Fixture(); counts = Counter()
    fx.left_click(fx.face_point("Box", 2))
    counts.check("click selects the face", fx.selection() == ["Box[Face2]"])
    fx.close()
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

#: The faces of each target are probed for visibility; targets are
#: (label, root object name, link path inside the root).
TARGETS = (
    ("Box", "Box", ""),
    ("Cyl", "Cyl", ""),
    ("Lnk", "Comp", "Lnk."),
    ("Plate", "Plate", ""),
    ("Inner", "Comp", "Inner."),
)


class Counter:
    """Pass/fail counters in the format the GUI evidence runner reads."""

    def __init__(self, title="VIEWPORT"):
        self.title = title
        self.passed = 0
        self.failed = 0

    def check(self, label, condition, detail=""):
        ok = bool(condition)
        self.passed += int(ok)
        self.failed += int(not ok)
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)
        return ok

    def finish(self):
        print("%s: %d pass, %d fail" % (self.title, self.passed, self.failed), flush=True)
        return 1 if self.failed else 0


class Fixture:
    """Document, canvas and QTest helpers. Build once per check, call ``close()`` at the end."""

    def __init__(self, name="vp_fixture", layout=True):
        import FoamApp
        import FoamGui
        import Part
        from PySide6 import QtCore, QtGui, QtTest, QtWidgets

        self.FoamApp, self.Gui, self.Part = FoamApp, FoamGui, Part
        self.QtCore, self.QtGui, self.QtTest, self.QtWidgets = QtCore, QtGui, QtTest, QtWidgets
        self.app = QtWidgets.QApplication.instance()
        self.window = FoamGui.getMainWindow()

        module = Path(__file__).resolve().parents[1]
        if str(module) not in sys.path:
            sys.path.append(str(module))
        from Gui.commands import session
        from Gui.history_observer import install as install_history

        self.doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(self.doc.Name)
        FoamGui.setActiveDocument(self.doc.Name)
        self.view = FoamGui.activeDocument().activeView()
        session(self.doc)
        install_history().reconcile(self.doc, "fixture")

        self.box = self.doc.addObject("Part::Feature", "Box")
        self.box.Shape = Part.makeBox(20, 20, 20)
        self.cyl = self.doc.addObject("Part::Feature", "Cyl")
        self.cyl.Shape = Part.makeCylinder(6, 20, FoamApp.Vector(40, 10, 0))
        plate = Part.makeBox(20, 20, 10, FoamApp.Vector(0, -40, 0)).cut(
            Part.makeCylinder(4, 10, FoamApp.Vector(10, -30, 0)))
        self.plate = self.doc.addObject("Part::Feature", "Plate")  # a through-hole to heal
        self.plate.Shape = plate
        self.src = self.doc.addObject("Part::Feature", "Src")
        self.src.Shape = Part.makeBox(20, 20, 20)
        self.comp = self.doc.addObject("App::Part", "Comp")
        self.link = self.doc.addObject("App::Link", "Lnk")
        self.link.LinkedObject = self.src
        self.comp.addObject(self.link)
        self.inner = self.doc.addObject("Part::Feature", "Inner")  # a plain body owned by the component
        self.inner.Shape = Part.makeBox(20, 20, 20, FoamApp.Vector(40, 50, 0))
        self.comp.addObject(self.inner)
        self.link.Placement = FoamApp.Placement(FoamApp.Vector(0, 50, 0), FoamApp.Rotation())
        self.doc.recompute()
        self.src.ViewObject.Visibility = False
        self.canvas = self._find_canvas()
        self._points = None
        self.axonometric()

    def axonometric(self):
        """Isometric camera, fitted, at rest; True when it got there.

        W7-X27 (BUG-3500, as BUG-3170): ``viewAxonometric()`` animates the camera and a ``fitAll()`` straight after
        it ends the animation where it stands, so the view stayed at the new document's Top view and face points
        were read edge-on. Wait until the orientation is the isometric one and the camera is still, then fit, then
        wait for the camera and canvas to be still again before any point is read. A request made while the new
        view is still being set up can be dropped: a camera request made in the same event-loop turn as the
        document's first objects and recompute is cancelled when the queued redraw runs (camera stays at Top,
        probe_axo in W7/X27). So events are let through first, and the request is repeated, at most three times."""
        self.wait(300)
        iso = False
        for attempt in range(1, 4):
            self.view.viewAxonometric()
            iso = self._orientation_settles()
            if iso:
                break
        self.view.fitAll()
        still = self.stable()
        self._points = None
        print("[INFO] fixture camera: isometric %s (request %d), still %s, %s" % (
            iso, attempt, still, self._orientation()), flush=True)
        return iso and still

    def _orientation(self):
        return tuple(round(v, 4) for v in self.view.getCameraOrientation().Q)

    def _orientation_settles(self, timeout=2.5):
        """Wait for the camera to reach the isometric orientation (any of the four sign-equivalent quaternions of
        the stock isometric view, compared on the view direction) and stop there."""
        end = time.monotonic() + timeout
        last, same = None, 0
        while time.monotonic() < end:
            self.wait(100)
            d = self.view.getViewDirection()
            now = self._orientation()
            iso = all(abs(abs(c) - 0.57735) < 0.01 for c in ((d.x, d.y, d.z) if hasattr(d, "x") else tuple(d)))
            same = same + 1 if (now == last and iso) else 0
            last = now
            if same >= 3:
                return True
        return False

    def _canvas_state(self):
        corner, size = (0, 0), (0, 0)
        if self.canvas is not None:
            point = self.canvas.mapToGlobal(self.QtCore.QPoint(0, 0))
            corner, size = (point.x(), point.y()), (self.canvas.width(), self.canvas.height())
        camera = self.view.getCameraNode()
        return corner, size, tuple(round(c, 5) for c in camera.position.getValue().getValue()), self._orientation()

    def stable(self, timeout=4.0):
        """Wait until the canvas position, size and camera are unchanged for 3 reads 100 ms apart (BUG-3170)."""
        end = time.monotonic() + timeout
        last, same = None, 0
        while time.monotonic() < end and same < 3:
            self.wait(100)
            now = self._canvas_state()
            same = same + 1 if now == last else 0
            last = now
        return same >= 3

    # ------------------------------------------------------------- plumbing
    def settle(self, n=20):
        for _ in range(n):
            self.app.processEvents()

    def wait(self, ms=150):
        self.QtTest.QTest.qWait(ms)
        self.settle(10)

    def _find_canvas(self):
        for w in self.window.findChildren(self.QtWidgets.QWidget):
            if w.isVisible() and (w.inherits("QOpenGLWidget") or w.inherits("QGLWidget")):
                p = w.parentWidget()
                while p is not None and not p.inherits("Gui::View3DInventorViewer"):
                    p = p.parentWidget()
                if p is not None:
                    return w
        return None

    def close(self):
        try:
            self.Gui.Selection.clearSelection()
            self.FoamApp.closeDocument(self.doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass

    # ------------------------------------------------------- screen mapping
    def _ratio(self):
        return self.canvas.devicePixelRatioF()

    def to_qt(self, scene_point):
        cx, cy = self.view.getPointOnScreen(scene_point)
        height = self.view.getSize()[1]
        ratio = self._ratio()
        return self.QtCore.QPoint(int(cx / ratio), int((height - cy - 1) / ratio))

    def pick_at(self, pt):
        """The raw ``getObjectInfo`` dict under a Qt point (None when empty)."""
        ratio = self._ratio()
        height = self.view.getSize()[1]
        return self.view.getObjectInfo((int(pt.x() * ratio), int(height - pt.y() * ratio - 1)), 4.0)

    def _shape(self, root, path):
        return self.Part.getShape(self.doc.getObject(root), path, transform=True)

    def visible_faces(self):
        """``{(label, face_number): QPoint}`` for faces whose centre is the visible pick."""
        if self._points is not None:
            return self._points
        self.stable()  # BUG-3500: points are read on a camera and canvas at rest
        found = {}
        for label, root, path in TARGETS:
            try:
                shape = self._shape(root, path)
            except Exception:  # noqa: BLE001 - link not resolvable
                continue
            for index, face in enumerate(shape.Faces):
                try:
                    pt = self.to_qt(face.CenterOfMass)
                    info = self.pick_at(pt)
                except Exception:  # noqa: BLE001
                    continue
                if not info:
                    continue
                parent = info.get("ParentObject")
                hit_root = parent.Name if parent is not None else info.get("Object")
                hit_sub = str(info.get("SubName") if parent is not None else (info.get("Component") or ""))
                if hit_root == root and hit_sub == path + "Face%d" % (index + 1):
                    found[(label, index + 1)] = pt
        self._points = found
        return found

    def face_point(self, label, face):
        return self.visible_faces()[(label, face)]

    def faces_of(self, label):
        return sorted(n for (lab, n) in self.visible_faces() if lab == label)

    # ------------------------------------------------------- real input
    def _mods(self, ctrl=False, shift=False, alt=False):
        m = self.QtCore.Qt.NoModifier
        if ctrl:
            m |= self.QtCore.Qt.ControlModifier
        if shift:
            m |= self.QtCore.Qt.ShiftModifier
        if alt:
            m |= self.QtCore.Qt.AltModifier
        return m

    def click(self, pt, button=None, ctrl=False, shift=False, alt=False, settle=30):
        button = button or self.QtCore.Qt.LeftButton
        self.QtTest.QTest.mouseClick(self.canvas, button, self._mods(ctrl, shift, alt), pt)
        self.settle(settle)

    def left_click(self, pt, **mods):
        self.click(pt, self.QtCore.Qt.LeftButton, **mods)

    def ctrl_click(self, pt):
        self.click(pt, self.QtCore.Qt.LeftButton, ctrl=True)

    def shift_click(self, pt):
        self.click(pt, self.QtCore.Qt.LeftButton, shift=True)

    def right_click(self, pt, **mods):
        self.click(pt, self.QtCore.Qt.RightButton, **mods)

    def drag(self, p0, p1, button=None, steps=8, ctrl=False, shift=False):
        """Press at *p0*, move in *steps* to *p1*, release: a real drag."""
        button = button or self.QtCore.Qt.RightButton
        mods = self._mods(ctrl, shift)
        test = self.QtTest.QTest
        test.mousePress(self.canvas, button, mods, p0)
        self.settle(5)
        for i in range(1, steps + 1):
            x = p0.x() + (p1.x() - p0.x()) * i // steps
            y = p0.y() + (p1.y() - p0.y()) * i // steps
            self.QtTest.QTest.mouseMove(self.canvas, self.QtCore.QPoint(x, y))
            self.settle(3)
        test.mouseRelease(self.canvas, button, mods, p1)
        self.settle(30)

    def right_drag(self, p0, p1, **kw):
        self.drag(p0, p1, self.QtCore.Qt.RightButton, **kw)

    def blank_point(self):
        return self.QtCore.QPoint(6, 6)

    # ------------------------------------------------------- selection
    def selection(self):
        """Selection read-out: ``['Box[Face2,Face3]', 'Cyl[WHOLE]']``."""
        out = []
        for e in self.Gui.Selection.getSelectionEx("", 0):
            subs = [s for s in (e.SubElementNames or ()) if s]
            out.append("%s[%s]" % (e.Object.Name, ",".join(subs) if subs else "WHOLE"))
        return out

    def selection_items(self):
        """``[(root object name, sub name), ...]`` for each selected element."""
        out = []
        for e in self.Gui.Selection.getSelectionEx("", 0):
            subs = [s for s in (e.SubElementNames or ())] or [""]
            out += [(e.Object.Name, s) for s in subs]
        return out

    def select(self, *items):
        """Set the selection by API: ``"Box"``, ``"Box.Face1"``, ``("Comp", "Lnk.Face1")``."""
        self.Gui.Selection.clearSelection()
        for item in items:
            if isinstance(item, tuple):
                name, sub = item
            else:
                name, _, sub = item.partition(".")
            if sub:
                self.Gui.Selection.addSelection(self.doc.Name, name, sub)
            else:
                self.Gui.Selection.addSelection(self.doc.Name, name)
        self.settle()

    def clear(self):
        self.Gui.Selection.clearSelection()
        self.settle()

    def undo_depth(self):
        return self.doc.UndoCount

    # ------------------------------------------------------- UI read-outs
    def prompt(self):
        from Gui import statusbar

        body = statusbar._BODY[0]
        if body is None:
            return ""
        # BUG-2178: label.text() is the text elided to the label's current
        # width (the status-bar width depends on the window), so a prompt
        # check read "Component filter: sele...". The prompt's content is what
        # setText received (_full_text); the tooltip carries it too, so a
        # truncated display stays recoverable.
        label = body._foamcad_prompt
        return getattr(label, "_full_text", label.text())

    def set_filter(self, mode):
        from Gui import statusbar

        statusbar.set_selection_filter(mode)
        self.settle()

    def menu_rows(self, menu, depth=0):
        rows = []
        for a in menu.actions():
            if a.isSeparator():
                continue
            text = a.text().replace("&", "")
            rows.append(("  " * depth) + text + ("" if a.isEnabled() else " (disabled)"))
            if a.menu() is not None:
                rows += self.menu_rows(a.menu(), depth + 1)
        return rows

    def capture_menu(self, trigger, delay=700):
        """Run *trigger* (which opens a popup); return its row texts, or None.

        The popup is read from a timer because the menu's ``exec`` blocks the
        trigger; it is closed after reading.
        """
        seen = {}

        def read(pop):
            seen["rows"] = self.menu_rows(pop)
            pop.close()

        self._when_popup(read, delay, trigger)
        self.settle()
        return seen.get("rows")

    def _when_popup(self, read, delay, trigger):
        """Run *trigger*; call ``read(popup)`` as soon as a popup is shown, within *delay* ms.

        A 10 ms timer polls (the menu's ``exec`` blocks the trigger): a popup that a lost window
        activation closes again is still read, where one read at *delay* missed it (BUG-2178).
        """
        timer = self.QtCore.QTimer()
        timer.setInterval(10)
        started = time.perf_counter()
        state = {"done": False}

        def poll():
            pop = self.app.activePopupWidget()
            if pop is not None and pop.isVisible():
                timer.stop()
                state["done"] = True
                read(pop)
            elif time.perf_counter() - started > delay / 1000.0:
                timer.stop()
                state["done"] = True
                active = self.app.activeWindow() is not None
                print("INFO no popup within %d ms of the trigger (application window active: %s)"
                      % (delay, active), flush=True)

        timer.timeout.connect(poll)
        timer.start()
        trigger()
        while not state["done"]:
            self.wait(20)
        timer.stop()

    def pick_menu_row(self, trigger, label, delay=700):
        """Run *trigger*, then trigger the popup row whose text is *label*.

        Returns ``(rows, triggered)``: all row texts, and whether a row matched
        (matching ignores the ``&`` accelerator and a trailing ``…``).
        """
        seen = {"rows": None, "hit": False}

        def read(pop):
            seen["rows"] = self.menu_rows(pop)
            for action in self._all_actions(pop):
                if action.text().replace("&", "").rstrip("… ") == label and action.isEnabled():
                    seen["hit"] = True
                    action.trigger()
                    break
            pop.close()

        self._when_popup(read, delay, trigger)
        self.settle(40)
        return seen["rows"], seen["hit"]

    def _all_actions(self, menu):
        for a in menu.actions():
            yield a
            if a.menu() is not None:
                yield from self._all_actions(a.menu())

    def right_click_menu(self, pt, delay=700, **mods):
        """Real right-click on the canvas; the menu rows that appeared (None = no popup)."""
        return self.capture_menu(lambda: self.right_click(pt, **mods), delay)
