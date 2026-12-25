# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W2 N9-12, in-canvas handles and previews.

Input route: real QTest mouse press/move/release on the 3D viewport widget (the Coin
dragger is found by pressing along its axis, never assumed), real key clicks into the
pill and the dock, ribbon click for Pull. Routes that are not real input are named in
the check label ("API:").

Contract under test (PLAN-015 8.1, N9-12): the handle, the pill and the dock field give one
value; typed entry, unit change, drag and re-edit keep it; labels never cover the
handle and never swallow picks; rapid previews coalesce (newest wins); Esc restores;
Enter/OK is one commit; a preview is never saved as the feature.

    python Distribution/gui_evidence.py --script Test/w2_handles_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import os
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from Gui import options_host
    from foamcad.facade import Quantity

    passed = failed = 0
    Q = QtCore.Qt

    # Red-before evidence: FOAMCAD_W2_RED_MANIPULATOR=<path to the pre-change manipulator.py>
    # swaps that source in for Gui.manipulator, so the same build gives the red run.
    red_source = os.environ.get("FOAMCAD_W2_RED_MANIPULATOR")
    if red_source:
        import importlib.util
        import Gui.manipulator as _current
        spec = importlib.util.spec_from_file_location("Gui.manipulator", red_source)
        old_module = importlib.util.module_from_spec(spec)
        old_module.__package__ = "Gui"
        sys.modules["Gui.manipulator"] = old_module
        spec.loader.exec_module(old_module)
        import Gui as _gui_package
        _gui_package.manipulator = old_module
        print("RED MODE: Gui.manipulator replaced by %s (consume_escape present: %s)"
              % (red_source, hasattr(old_module.ParameterHandle, "consume_escape")), flush=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()

    log_path = os.environ.get("FOAMCAD_W2_LOG")

    started_at = time.time()

    def say(text):
        text = "%6.1fs %s" % (time.time() - started_at, text)
        print(text, flush=True)
        if log_path:
            with open(log_path, "a", encoding="utf-8") as handle:
                handle.write(text + chr(10))

    if log_path:
        import faulthandler
        _fh = open(log_path + ".stacks", "w")
        faulthandler.dump_traceback_later(150, repeat=True, file=_fh)  # where a hang sits

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        say("[%s] %s" % ("PASS" if condition else "FAIL", label))
        return bool(condition)

    def settle(ms=80):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.004)

    def commit_settle(doc, undo0, ms=1500, wait_s=12.0):
        """W6-C3 BUG-3128: after Enter, settle *ms*, then wait (up to *wait_s*) for the commit's undo step. Under
        load (six live sessions) a commit took longer than the fixed 1.5 s, and the check read the model before it
        (w2handles_r1: 'committed +0.000'). A commit that never comes still fails the check that follows."""
        settle(ms)
        end = time.time() + wait_s
        while doc.UndoCount == undo0 and time.time() < end:
            settle(100)
        settle(200)

    # ---- viewport + real mouse -------------------------------------------------------
    def viewport():
        mdi = window.findChild(QtWidgets.QMdiArea)
        sub = mdi.currentSubWindow() if mdi is not None else None
        view = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
        return view.viewport() if view is not None else None

    def to_qt(view, vp, world):
        x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
        ratio = vp.devicePixelRatioF()
        return QtCore.QPoint(round(x / ratio), round(vp.height() - (y + 1) / ratio))

    def mouse_move(vp, pos, buttons=Q.NoButton):
        ev = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(pos),
                               QtCore.QPointF(vp.mapToGlobal(pos)), Q.NoButton, buttons, Q.NoModifier)
        app.sendEvent(vp, ev)

    def mouse_press(vp, pos):
        mouse_move(vp, pos)
        settle(30)
        QtTest.QTest.mousePress(vp, Q.LeftButton, Q.NoModifier, pos)

    def mouse_drag_to(vp, pos):
        mouse_move(vp, pos, Q.LeftButton)

    def mouse_release(vp, pos):
        QtTest.QTest.mouseRelease(vp, Q.LeftButton, Q.NoModifier, pos)

    def anchor(handle):
        return handle.handle_point()

    def axis_of(handle):
        d = FoamApp.Vector(handle.direction)
        d.normalize()
        return d

    def find_grip(view, vp, handle):
        origin, axis = anchor(handle), axis_of(handle)
        for factor in (0.6, 0.9, 0.3, 1.2, 0.0, -0.6, -0.9, 1.5, -0.3):
            w = origin + axis * (handle.scale * factor)
            pos = to_qt(view, vp, (w.x, w.y, w.z))
            if not vp.rect().contains(pos):
                continue
            mouse_press(vp, pos)
            settle(40)
            if handle.moving:
                return pos, axis
            mouse_release(vp, pos)
            settle(20)
        return None, axis

    def screen_dir(view, vp, handle, axis):
        o = anchor(handle)
        a = to_qt(view, vp, (o.x, o.y, o.z))
        b_world = o + axis * handle.scale
        b = to_qt(view, vp, (b_world.x, b_world.y, b_world.z))
        dx, dy = b.x() - a.x(), b.y() - a.y()
        n = math.hypot(dx, dy)
        return (dx / n, dy / n) if n > 1.0 else (0.0, 0.0)

    def drag_handle(view, vp, handle, pixels, steps=6, release=True, delay=15):
        """Real press-move-release along the handle axis. Returns the grip or None."""
        say("  step: find grip, drag %d px" % pixels)
        grip, axis = find_grip(view, vp, handle)
        if grip is None:
            return None
        ux, uy = screen_dir(view, vp, handle, axis)
        for s in range(1, steps + 1):
            f = pixels * s / float(steps)
            mouse_drag_to(vp, QtCore.QPoint(int(grip.x() + ux * f), int(grip.y() + uy * f)))
            settle(delay)
        if release:
            mouse_release(vp, QtCore.QPoint(int(grip.x() + ux * pixels), int(grip.y() + uy * pixels)))
            settle(80)
        return grip, (ux, uy)

    def dock():
        return options_host._find()

    def pill_of(d):
        h = getattr(d, "_foamcad_handle", None)
        return getattr(h, "pill", None)

    def field(d, name):
        return d._foamcad_fields[name]

    def close_dock():
        d = dock()
        if d is not None and d.isVisible() and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
        settle(150)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    shared = []

    def fresh_doc(name):
        """One document for the whole run: newDocument/closeDocument per scenario hung
        or faulted intermittently under load (see P0.md); objects are cleared instead."""
        if not shared:
            shared.append(FoamApp.newDocument("w2_handles"))
        doc = shared[0]
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        for obj in list(reversed(doc.Objects)):
            try:
                doc.removeObject(obj.Name)
            except Exception:  # noqa: BLE001
                pass
        doc.recompute()
        return doc

    def new_scene(name, size=20):
        say("  step: new scene %s" % name)
        doc = fresh_doc(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        session(doc)
        install_history().reconcile(doc, name)
        box = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(size), width=mm(size),
                     height=mm(size))).created[0].identifier
        body = doc.getObject(box)
        view.fitAll()
        settle(700)
        return doc, view, body

    def top_face(body):
        return next(i for i, f in enumerate(body.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)

    def open_pull(doc, body, face=None):
        face = face or top_face(body)
        say("  step: open Pull on Face%d" % face)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, body.Name, "Face%d" % face)
        settle(150)
        button = next(w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pull")
                      if w.isVisible())
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        settle(900)
        d = dock()
        # BUG-3189: Pull remembers the last unit (S3 leaves inches); every scenario starts in mm
        units = field(d, "distance")[1] if d is not None and "distance" in getattr(d, "_foamcad_fields", {}) else None
        if units is not None and units.currentText() != "mm":
            units.setCurrentIndex(units.findText("mm"))  # API: test set-up, not the input under test
            settle(200)
        return d

    def tab_back_to(p, h, name, tries=4):
        """BUG-3189: Tab accepts and moves the pill to the next dimension (A1-04); Tab on to `name` again."""
        for _ in range(tries):
            if h.name == name:
                return True
            QtTest.QTest.keyClick(p.line_edit, Q.Key_Tab)
            settle(200)
        return h.name == name

    def tallest(doc):
        solids = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids and o.Visibility]
        return max(solids, key=lambda o: o.Shape.BoundBox.ZLength) if solids else None

    def zlen(doc):
        o = tallest(doc)
        return o.Shape.BoundBox.ZLength if o is not None else float("nan")

    def pill_text(p):
        return p.line_edit.text().strip()

    def type_into_pill(p, text):
        edit = p.line_edit
        QtTest.QTest.mouseClick(edit, Q.LeftButton, Q.NoModifier, edit.rect().center())
        settle(60)
        QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(edit, text)
        settle(60)

    # ---- spy on previews (coalescing) ------------------------------------------------
    import Gui.preview as preview_module
    spy_calls = []
    original_show = preview_module.show

    def spy_show(command_id, params):
        spy_calls.append((command_id, dict(params)))
        return original_show(command_id, params)

    preview_module.show = spy_show

    def as_mm(q):
        v = getattr(q, "value", q)
        u = getattr(q, "unit", "mm")
        return float(v) * {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}.get(str(u), 1.0)

    only = [x for x in os.environ.get("FOAMCAD_W2_ONLY", "").split(",") if x]

    def scenario(name, body_fn):
        if only and name.split()[0] not in only:
            return
        say("---- %s" % name)
        try:
            body_fn()
        except Exception:
            say(traceback.format_exc())
            check("%s completes without exception" % name, False)
        finally:
            try:
                close_dock()
            except Exception:  # noqa: BLE001
                pass

    vp = None

    # ================= S1: drag, pill and field agree; handle follows =================
    def s1():
        nonlocal vp
        doc, view, body = new_scene("w2h_s1")
        vp = viewport()
        check("3D viewport widget is a QOpenGLWidget (real input target)",
              vp is not None and vp.inherits("QOpenGLWidget"))
        d = open_pull(doc, body)
        if not check("Pull opens with a handle and a pill", d is not None and pill_of(d) is not None):
            return
        h, p = d._foamcad_handle, pill_of(d)
        widget, units = field(d, "distance")
        z0, undo0, objs0 = zlen(doc), doc.UndoCount, len(doc.Objects)
        got = drag_handle(view, vp, h, 70)
        if not check("a real press picks the handle and 70 px drag moves it", got is not None and abs(widget.value()) > 1e-6):
            return
        v = widget.value()
        check("pill text equals the field after the drag (%r vs %r)" % (pill_text(p), v),
              abs(float(pill_text(p)) - v) < max(1e-3, abs(v) * 1e-3))
        expect = h.position + axis_of(h) * v
        check("handle sits on the dragged face (error %.4g mm)" % (anchor(h) - expect).Length,
              (anchor(h) - expect).Length < 1e-6)
        settle(700)
        check("a preview was never saved as the feature during the drag (objects %d->%d, undo %d->%d, z %.3f->%.3f)"
              % (objs0, len(doc.Objects), undo0, doc.UndoCount, z0, zlen(doc)),
              len(doc.Objects) == objs0 and doc.UndoCount == undo0 and abs(zlen(doc) - z0) < 1e-9)
        # typed value moves the handle to the typed place. BUG-3189, D9 (INTERACTION-CONTRACT.md): Tab only
        # accepts a typed value; Enter commits one undo step and rebuilds the form (the tool stays armed), so
        # nothing of the old form is read after Enter.
        type_into_pill(p, "12")
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Tab)
        settle(500)
        check("typed 12 + Tab sets the field to 12 (%r)" % widget.value(), abs(widget.value() - 12.0) < 1e-9)
        check("Tab cycles on and back to the distance dimension", tab_back_to(p, h, "distance"))
        check("handle moved to the typed value (%.4g mm along the axis)"
              % ((anchor(h) - h.position).dot(axis_of(h))),
              abs((anchor(h) - h.position).dot(axis_of(h)) - 12.0) < 1e-6)
        check("document still unchanged after typed preview (undo %d)" % doc.UndoCount, doc.UndoCount == undo0)
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)
        commit_settle(doc, undo0)
        check("Enter commits exactly one undo step (%d -> %d)" % (undo0, doc.UndoCount),
              doc.UndoCount == undo0 + 1)
        check("committed geometry agrees with the typed value (%.4f -> %.4f, +12)" % (z0, zlen(doc)),
              abs(zlen(doc) - z0 - 12.0) < 1e-6)

    scenario("S1 drag/type agreement and one commit", s1)

    # ================= S2: typed value then drag: the pill follows the drag ============
    def s2():
        doc, view, body = new_scene("w2h_s2")
        d = open_pull(doc, body)
        if not check("S2 Pull opens", d is not None and pill_of(d) is not None):
            return
        h, p = d._foamcad_handle, pill_of(d)
        widget, _ = field(d, "distance")
        z0, undo0 = zlen(doc), doc.UndoCount
        type_into_pill(p, "12")
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Tab)  # BUG-3189, D9: Tab accepts, Enter would commit
        settle(400)
        check("S2 typed 12 + Tab is accepted, nothing committed (%r, undo %d->%d)"
              % (widget.value(), undo0, doc.UndoCount), abs(widget.value() - 12.0) < 1e-9 and doc.UndoCount == undo0)
        check("S2 Tab cycles on and back to the distance dimension", tab_back_to(p, h, "distance"))
        got = drag_handle(view, viewport(), h, 60)
        if not check("S2 drag after typing moves the field (%r)" % widget.value(),
                     got is not None and abs(widget.value() - 12.0) > 1e-6):
            return
        v = widget.value()
        check("S2 pill shows the dragged value, not the stale typed one (%r vs %r)" % (pill_text(p), v),
              abs(float(pill_text(p)) - v) < max(1e-3, abs(v) * 1e-3))
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)
        commit_settle(doc, undo0)
        check("S2 Enter after a drag keeps the dragged value (not the stale typed 12): committed +%.3f vs dragged %.3f"
              " (undo %d->%d)" % (zlen(doc) - z0, v, undo0, doc.UndoCount), abs(zlen(doc) - z0 - v) < 1e-3 and doc.UndoCount == undo0 + 1)

    scenario("S2 type then drag then Enter", s2)

    # ================= S3: unit change keeps the quantity everywhere ==================
    def s3():
        doc, view, body = new_scene("w2h_s3")
        d = open_pull(doc, body)
        if not check("S3 Pull opens", d is not None and pill_of(d) is not None):
            return
        h, p = d._foamcad_handle, pill_of(d)
        widget, units = field(d, "distance")
        z0, undo0 = zlen(doc), doc.UndoCount
        if drag_handle(view, viewport(), h, 70) is None:
            check("S3 drag found the handle", False)
            return
        mm_value = widget.value()
        units.setFocus()
        settle(60)
        QtTest.QTest.keyClicks(units, "i")  # keyboard search: 'in'
        settle(400)
        check("S3 unit combo now reads 'in' (%s)" % units.currentText(), units.currentText() == "in")
        check("S3 the field converted and kept its quantity (%.5g in = %.4g mm)"
              % (widget.value(), mm_value), abs(widget.value() * 25.4 - mm_value) < 1e-3)
        check("S3 pill unit label follows (%r)" % p.units_label.text(), p.units_label.text() == "in")
        check("S3 pill text is the converted value (%r vs %.5g)" % (pill_text(p), widget.value()),
              abs(float(pill_text(p)) - widget.value()) < max(1e-3, abs(widget.value()) * 1e-3))
        dist = (anchor(h) - h.position).dot(axis_of(h))
        check("S3 handle still sits at the same place (%.4g mm vs %.4g mm)" % (dist, mm_value),
              abs(dist - mm_value) < 1e-3)
        h.sync()  # D8 (BUG-3542): one value box; while the pill is up it is the caption, with its unit
        h.layer.refresh()
        check("S3 the pill is the handle's one value box", p.widget.isVisible() and h.name not in h.layer.entries)
        p.hide()
        h.layer.refresh()
        caption = h.layer.entries[h.name].units.text() if h.name in h.layer.entries else ""
        check("S3 handle caption names inches without the pill (%r)" % caption, caption == "in")
        p.show()
        b0 = widget.value()
        if drag_handle(view, viewport(), h, 40) is None:
            check("S3 drag in inches found the handle", False)
            return
        dist = (anchor(h) - h.position).dot(axis_of(h))
        check("S3 after a drag in inches the handle matches the field (%.4g mm vs %.4g in)" % (dist, widget.value()),
              abs(dist - widget.value() * 25.4) < 1e-3 and abs(widget.value() - b0) > 1e-6)
        type_into_pill(p, "0.5")
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Tab)  # BUG-3189, D9: Tab accepts, Enter commits
        settle(500)
        check("S3 typed 0.5 in the current unit sets 0.5 in (%r)" % widget.value(), abs(widget.value() - 0.5) < 1e-9)
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)
        commit_settle(doc, undo0)
        check("S3 commit makes one step and 0.5 in = 12.7 mm (%.4f)" % (zlen(doc) - z0),
              doc.UndoCount == undo0 + 1 and abs(zlen(doc) - z0 - 12.7) < 1e-6)

    scenario("S3 unit change", s3)

    # ================= S4: rapid drag coalesces previews; newest wins =================
    def s4():
        doc, view, body = new_scene("w2h_s4")
        d = open_pull(doc, body)
        if not check("S4 Pull opens", d is not None and pill_of(d) is not None):
            return
        h = d._foamcad_handle
        widget, _ = field(d, "distance")
        settle(600)
        undo0, z0 = doc.UndoCount, zlen(doc)
        del spy_calls[:]
        got = drag_handle(view, viewport(), h, 90, steps=40, delay=4)
        if not check("S4 fast drag found the handle", got is not None):
            return
        settle(1500)
        n = len(spy_calls)
        check("S4 40 mouse moves produced fewer previews (%d) than moves" % n, 0 < n < 40)
        last = as_mm(spy_calls[-1][1].get("distance", 0.0)) if spy_calls else float("nan")
        _, units = field(d, "distance")
        final = as_mm(Quantity(widget.value(), units.currentText()))  # BUG-3189: the field's unit, in mm
        check("S4 the last preview carries the final value (preview %.4g mm vs field %.4g mm)" % (last, final),
              abs(last - final) < 1e-3)
        check("S4 no preview left the document changed (undo %d->%d, z %.3f->%.3f)" % (undo0, doc.UndoCount, z0, zlen(doc)),
              doc.UndoCount == undo0 and abs(zlen(doc) - z0) < 1e-9)

    scenario("S4 coalescing", s4)

    # ================= S5: Esc order =================================================
    def s5():
        doc, view, body = new_scene("w2h_s5")
        d = open_pull(doc, body)
        if not check("S5 Pull opens", d is not None and pill_of(d) is not None):
            return
        h, p = d._foamcad_handle, pill_of(d)
        widget, _ = field(d, "distance")
        v0, z0, undo0, objs0 = widget.value(), zlen(doc), doc.UndoCount, len(doc.Objects)
        vpw = viewport()
        grip = drag_handle(view, vpw, h, 60, release=False)
        if not check("S5 pressed and dragging (%r)" % widget.value(), grip is not None and h.moving):
            return
        QtTest.QTest.keyClick(vpw, Q.Key_Escape)
        settle(300)
        mouse_release(vpw, QtCore.QPoint(grip[0].x(), grip[0].y()))
        settle(300)
        d2 = dock()
        # BUG-4419 (lead decision): an Esc during a drag cancels the drag only; the next one closes the tool
        check("S5 Esc during a drag puts the value back, the tool stays open (%r, %r)" % (v0, widget.value()),
              d2 is not None and d2.isVisible() and abs(widget.value() - v0) < 1e-9 and not h.moving)
        check("S5 ... and the shape, with no undo step (undo %d->%d, z %.3f->%.3f)"
              % (undo0, doc.UndoCount, z0, zlen(doc)), doc.UndoCount == undo0 and abs(zlen(doc) - z0) < 1e-9)
        QtTest.QTest.keyClick(vpw, Q.Key_Escape)
        settle(300)
        check("S5 the next Esc closes the tool", dock() is None or not dock().isVisible())
        d = open_pull(doc, body)  # again, for Esc with typed text in the pill
        p2 = pill_of(d) if d is not None else None
        if check("S5 Pull opens again", p2 is not None):
            type_into_pill(p2, "30")
            check("S5 field %r typed" % pill_text(p2), pill_text(p2) == "30")
            QtTest.QTest.keyClick(p2.line_edit, Q.Key_Escape)
            settle(300)
            check("S5 D9 (BUG-3128): one Esc in a pending pill field closes the tool",
                  dock() is None or not dock().isVisible())
        check("S5 nothing committed or left behind (objects %d->%d, undo %d->%d, z %.3f->%.3f)"
              % (objs0, len(doc.Objects), undo0, doc.UndoCount, z0, zlen(doc)),
              len(doc.Objects) == objs0 and doc.UndoCount == undo0 and abs(zlen(doc) - z0) < 1e-9)

    scenario("S5 Esc order", s5)

    # ================= S6: the pill never covers the handle; picks pass through ========
    def s6():
        doc, view, body = new_scene("w2h_s6")
        d = open_pull(doc, body)
        if not check("S6 Pull opens", d is not None and pill_of(d) is not None):
            return
        h, p = d._foamcad_handle, pill_of(d)
        vpw = viewport()
        parent = p.widget.parentWidget()
        # drive the handle near the top-right corner of the viewport (the case the 40 px
        # offset cannot satisfy): project a point 60 px from the top
        pt = h.position
        target = to_qt(view, vpw, (pt.x, pt.y, pt.z))
        spots = [(vpw.width() - 80, 55), (vpw.width() // 2, 45), (70, 55), (vpw.width() - 60, vpw.height() - 50)]
        bad = []
        for (sx, sy) in spots:
            ratio = vpw.devicePixelRatioF()
            far = view.getPointOnFocalPlane(int(sx * ratio), int(vpw.height() * ratio - sy * ratio))
            p.show()
            p._offset = None
            p.update_position(far)
            settle(60)
            rect = p.widget.geometry()
            if rect.adjusted(-4, -4, 4, 4).contains(QtCore.QPoint(sx, sy)):
                bad.append((sx, sy, rect.x(), rect.y(), rect.width(), rect.height()))
            if not parent.rect().contains(rect):
                bad.append(("outside", sx, sy))
        check("S6 the pill never sits over the handle it labels, at the edges either (%s)" % (bad or "all 4"),
              not bad)
        # move the pill by a real drag; it stays; a click where it was reaches the viewport
        p.show()
        p._offset = None
        p.update_position(h.handle_point())
        settle(100)
        before = p.widget.pos()
        grip = p.label.mapTo(p.widget.window(), p.label.rect().center())
        QtTest.QTest.mousePress(p.label, Q.LeftButton, Q.NoModifier, p.label.rect().center())
        QtTest.QTest.mouseMove(p.label, p.label.rect().center() + QtCore.QPoint(-120, 90))
        QtTest.QTest.mouseRelease(p.label, Q.LeftButton, Q.NoModifier, p.label.rect().center() + QtCore.QPoint(-120, 90))
        settle(100)
        after = p.widget.pos()
        check("S6 a real drag on the pill label moves it (%s -> %s)" % (before, after),
              (after - before).manhattanLength() > 40)
        d_view = window.findChild(QtWidgets.QMdiArea)
        seen = []

        class Tap(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if ev.type() == QtCore.QEvent.MouseButtonPress:
                    seen.append(ev.position().toPoint())
                return False
        tap = Tap(vpw)
        vpw.installEventFilter(tap)
        spot = before + QtCore.QPoint(10, 10)
        QtTest.QTest.mouseClick(vpw, Q.LeftButton, Q.NoModifier, spot)
        settle(200)
        vpw.removeEventFilter(tap)
        check("S6 a click where the moved pill used to be reaches the viewport (%d presses seen)" % len(seen),
              len(seen) >= 1)
        # a click on the pill is not a click on the model: tool stays open
        QtTest.QTest.mouseClick(p.label, Q.LeftButton, Q.NoModifier, p.label.rect().center())
        settle(200)
        check("S6 a click on the pill does not end the tool", dock() is not None and dock().isVisible())

    scenario("S6 label placement and picks", s6)

    # ================= S7: Pad flip: dragging back through zero reverses ==============
    def s7():
        import Part
        doc = fresh_doc("w2h_s7")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        session(doc)
        install_history().reconcile(doc, "w2h_s7")
        V = FoamApp.Vector
        sk = doc.addObject("Sketcher::SketchObject", "PadSk")
        pts = [(-10, -10), (10, -10), (10, 10), (-10, 10)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        view.fitAll()
        settle(500)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, sk.Name)
        settle(150)
        button = next((w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pad")
                       if w.isVisible()), None)
        if not check("S7 ribbon Pad button is present", button is not None):
            return
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        settle(900)
        d = dock()
        if not check("S7 Pad opens a handle", d is not None and getattr(d, "_foamcad_handle", None) is not None):
            return
        h = d._foamcad_handle
        length, _ = field(d, "length")
        rev = field(d, "reversed")[0]
        vpw = viewport()
        length.setValue(2.0)
        settle(300)
        undo0 = doc.UndoCount
        got = drag_handle(view, vpw, h, -260)  # well past zero, against the arrow
        check("S7 the drag found the Pad handle", got is not None)
        # W6-C3 BUG-3128: the flip through zero can rebuild the form (w2handles_r1: 'Internal C++ object
        # (QCheckBox) already deleted'); read the fields of the form that is open now
        settle(300)
        d = dock() or d
        length, _ = field(d, "length")
        rev = field(d, "reversed")[0]
        check("S7 dragging back through zero ticks Reverse direction (reversed=%s, length=%r)"
              % (rev.isChecked(), length.value()), rev.isChecked() and length.value() > 0)
        check("S7 the length never goes negative (%r)" % length.value(), length.value() > 0)
        p = pill_of(d)
        if rev.isChecked():
            check("S7 pill reads the magnitude %r" % pill_text(p), abs(float(pill_text(p)) - length.value()) < 1e-3 * length.value())
        value = length.value()
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)
        commit_settle(doc, undo0)
        solid = tallest(doc)
        bb = solid.Shape.BoundBox if solid is not None else None
        check("S7 commit made one step on the reversed side (undo %d->%d, zmin %.3f zmax %.3f, length %.3f)"
              % (undo0, doc.UndoCount, bb.ZMin if bb else 0, bb.ZMax if bb else 0, value),
              bb is not None and doc.UndoCount == undo0 + 1 and bb.ZMax < 1e-6 and abs(bb.ZLength - value) < 1e-3)

    scenario("S7 Pad flip through zero", s7)

    # ================= S8: re-edit keeps the committed value; drag, type, unit, commit =
    def s8():
        doc, view, body = new_scene("w2h_s8")
        d = open_pull(doc, body)
        if not check("S8 Pull opens", d is not None and pill_of(d) is not None):
            return
        p = pill_of(d)
        type_into_pill(p, "8")
        undo8 = doc.UndoCount
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)  # BUG-3189, D9: one Enter commits
        commit_settle(doc, undo8)
        z1 = zlen(doc)
        result = next((o for o in doc.Objects if "Distance" in o.PropertiesList), None)
        say("  objects: %s" % [(o.Name, o.TypeId, [q for q in o.PropertiesList if q in ("Distance", "Source", "ResultPolicy", "Height")])
                              for o in doc.Objects])
        if not check("S8 Pull result exists with Distance 8 (z %.3f)" % z1,
                     result is not None and abs(float(getattr(result.Distance, "Value", result.Distance)) - 8.0) < 1e-6):
            return
        from Gui.dimension_edit import open_dimension
        undo0 = doc.UndoCount
        d2 = open_dimension(result)  # API: the viewport double-click calls exactly this
        settle(900)
        d2 = dock()
        if not check("S8 re-edit opens a panel with a handle", d2 is not None and getattr(d2, "_foamcad_handle", None) is not None):
            return
        widget, units = field(d2, "value")
        check("S8 the field starts at the committed value (%r)" % widget.value(), abs(widget.value() - 8.0) < 1e-9)
        h2, p2 = d2._foamcad_handle, pill_of(d2)
        check("S8 the pill starts at the committed value (%r)" % pill_text(p2), abs(float(pill_text(p2)) - 8.0) < 1e-6)
        if drag_handle(view, viewport(), h2, 50) is None:
            check("S8 re-edit handle was found", False)
            return
        v = widget.value()
        check("S8 drag changed it (%r)" % v, abs(v - 8.0) > 1e-6)
        type_into_pill(p2, "15")
        QtTest.QTest.keyClick(p2.line_edit, Q.Key_Tab)  # BUG-3189, D9: Tab accepts, Enter commits
        settle(500)
        check("S8 typed 15 sets the field (%r)" % widget.value(), abs(widget.value() - 15.0) < 1e-9)
        units.setFocus()
        QtTest.QTest.keyClicks(units, "c")  # cm
        settle(400)
        check("S8 unit cm keeps 15 mm = 1.5 cm (%r %s)" % (widget.value(), units.currentText()),
              units.currentText() == "cm" and abs(widget.value() - 1.5) < 1e-9)
        QtTest.QTest.keyClick(p2.line_edit, Q.Key_Return)
        commit_settle(doc, undo0, ms=1800)
        res = doc.getObject(result.Name)
        dist = float(getattr(res.Distance, "Value", res.Distance))
        check("S8 commit stored 15 mm (Distance %.4f), one undo step (%d->%d), z %.3f"
              % (dist, undo0, doc.UndoCount, zlen(doc)),
              abs(dist - 15.0) < 1e-6 and doc.UndoCount == undo0 + 1 and abs(zlen(doc) - (z1 + 7.0)) < 1e-3)

    scenario("S8 re-edit after commit", s8)

    # ================= S9: invalid typed value: explained, tool open, corrected, one commit
    def s9():
        doc, view, body = new_scene("w2h_s9")
        d = open_pull(doc, body)
        if not check("S9 Pull opens", d is not None and pill_of(d) is not None):
            return
        p = pill_of(d)
        widget, _ = field(d, "distance")
        undo0, z0 = doc.UndoCount, zlen(doc)
        type_into_pill(p, "1e12")
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)
        settle(500)
        d1 = dock()
        check("S9 an out-of-range entry leaves the tool and the pill open",
              d1 is d and d1.isVisible() and p.widget is not None and p.widget.isVisible())
        check("S9 the field was not set to the invalid value (%r)" % widget.value(), widget.value() < 1e9)
        status = d._foamcad_status.text() if hasattr(d, "_foamcad_status") else ""
        check("S9 the prompt explains the range (%r)" % status, "Enter a value from" in status)
        check("S9 the pill tooltip explains it too (%r)" % p.line_edit.toolTip(),
              "Enter a value from" in p.line_edit.toolTip())
        check("S9 nothing committed (undo %d->%d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0)
        type_into_pill(p, "9")
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Tab)  # BUG-3189, D9: Tab accepts, Enter commits
        settle(500)
        check("S9 the corrected value applies (%r)" % widget.value(), abs(widget.value() - 9.0) < 1e-9)
        QtTest.QTest.keyClick(p.line_edit, Q.Key_Return)
        commit_settle(doc, undo0)
        check("S9 then exactly one commit of the corrected value (undo %d->%d, +%.3f)"
              % (undo0, doc.UndoCount, zlen(doc) - z0),
              doc.UndoCount == undo0 + 1 and abs(zlen(doc) - z0 - 9.0) < 1e-6)

    scenario("S9 invalid then corrected entry", s9)

    say("W2 HANDLES GUI: %d pass, %d fail" % (passed, failed))
    preview_module.show = original_show
    return 1 if failed else 0


if __name__ in ("__main__", "w2_handles_gui_check"):
    sys.exit(main())
