# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-6-9, F-6-20 and F-6-3: a component dragged in the Drag card, with the
mouse and by a typed move.

A part stops at the limit of its joint and the card says so, also while the button is down; a fixed part stays where it
is and the card says why; the partner of a gear, rack or screw joint comes along by its ratio; a lightweight part far away does not stop a drag.
"""
import os, sys, threading, time, traceback
from pathlib import Path
ROOT = str(Path(__file__).resolve().parents[1])
sys.path[:0] = [ROOT, ROOT + "/Test"]
from job_wait import wait_idle as _idle, resolve as _settled
DONE = threading.Event()  # the session goes on after this script
def _dog():
    if not DONE.wait(280):
        print("WATCHDOG", flush=True); os._exit(9)
threading.Thread(target=_dog, daemon=True).start()
def main():
    import math
    import FoamApp, FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from Gui.commands import invoke
    from Gui import options_host
    from foamcad.facade import Quantity
    Q = QtCore.Qt; mm = lambda v: Quantity(float(v), "mm"); passed = failed = 0
    window, app = FoamGui.getMainWindow(), QtWidgets.QApplication.instance()
    def check(label, ok, detail=""):
        nonlocal passed, failed
        passed += bool(ok); failed += not ok
        print("[%s] %s  (%s)" % ("PASS" if ok else "FAIL", label, detail), flush=True)
    def run(op, **p):
        r = _settled(invoke(op, **p))
        print("  >", op, getattr(r, "message", "")[:200], getattr(r, "warnings", ""), flush=True)
        return r
    def pump(ms=60):
        end = time.time() + ms / 1000
        while time.time() < end: app.processEvents(); time.sleep(0.005)
    def wait(cond, s=8):
        end = time.time() + s
        while time.time() < end and not cond(): app.processEvents(); time.sleep(0.01)
        return bool(cond())
    def card(): return next((d for d in window.findChildren(QtWidgets.QDialog) if d.objectName() == "FoamCADAssemblyDragCard" and d.isVisible()), None)
    doc = FoamApp.newDocument("Limits")
    try:
        def cyl(n, src, at, fix=False):
            run("CAD.ASSEMBLY.INSERT", assembly="Asm", source=src, name=n, fix_first=False)
            run("CAD.ASSEMBLY.PLACE", target=n, position=[mm(v) for v in at])
            if fix: run("CAD.ASSEMBLY.GROUND", assembly="Asm", target=n)
        for n, r, h in (("Boss", 4, 10), ("Rod", 4, 10), ("Tower", 5, 100)):
            o = doc.addObject("Part::Cylinder", n); o.Radius = r; o.Height = h
        doc.recompute()
        run("CAD.ASSEMBLY.CREATE", name="Asm")
        cyl("B", "Boss", (20, 0, 10), True); cyl("R", "Rod", (20, 0, 10)); cyl("T", "Tower", (100, 0, 0), True)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", name="J", joint_type="Slider", reference1="B.Face1", reference2="R.Face1", length_min=mm(0), length_max=mm(20))
        for n in ("Boss", "Rod", "Tower"): doc.getObject(n).ViewObject.Visibility = False
        _idle(); R, B = doc.R, doc.B; z0 = R.Placement.Base.z
        view = FoamGui.activeDocument().activeView(); view.viewFront(); view.fitAll(); pump(300)
        viewport = view.graphicsView().viewport(); ratio = viewport.devicePixelRatioF()
        def pix(p):
            x, y = view.getPointOnViewport(FoamApp.Vector(*p)); return (int(x / ratio), int(viewport.height() - y / ratio))
        def send(kind, at, button, buttons):
            app.sendEvent(viewport, QtGui.QMouseEvent(kind, QtCore.QPointF(*at), QtCore.QPointF(viewport.mapToGlobal(QtCore.QPoint(*at))), button, buttons, Q.NoModifier))
        def go(a, b, release=True, hook=None):
            for d in (6, 3, 0): send(QtCore.QEvent.MouseMove, (a[0] + d, a[1]), Q.NoButton, Q.NoButton); pump(60)
            send(QtCore.QEvent.MouseButtonPress, a, Q.LeftButton, Q.LeftButton); pump(60)
            for i in range(1, 11):
                send(QtCore.QEvent.MouseMove, (a[0] + (b[0] - a[0]) * i // 10, a[1] + (b[1] - a[1]) * i // 10), Q.NoButton, Q.LeftButton); pump(40)
            if hook: hook()
            send(QtCore.QEvent.MouseButtonRelease, b, Q.LeftButton, Q.NoButton); pump(200)
        def mid(o): c = o.Shape.BoundBox.Center; return (c.x, c.y, c.z)
        def far(o, dz): c = mid(o); return (c[0], c[1], c[2] + dz)
        def open_card(name):
            FoamGui.Selection.clearSelection(); FoamGui.Selection.addSelection(doc.Name, name); options_host.launched(True)
            FoamGui.runCommand("FoamCAD_AssemblyDrag"); wait(lambda: card() is not None); d = card()
            return d, d.findChild(QtWidgets.QLabel, "FoamCADDragStatus")
        def shut():
            if card(): card().reject(); wait(lambda: card() is None)
        # Drag card, a limited part
        d, status = open_card("R"); u = doc.UndoCount
        go(pix(mid(R)), pix(far(R, 5))); wait(lambda: "again" in status.text() or "annot" in status.text()); _idle()
        z = R.Placement.Base.z - z0; check("control: a drag of about 5 mm", 3 < z < 7, "z %.2f, %s" % (z, status.text()))
        go(pix(mid(R)), pix(far(R, 60)), hook=lambda: check("while the button is down the card names the limit", "limit" in status.text().lower(), status.text())); pump(500); _idle()
        z = R.Placement.Base.z - z0; check("a drag of 60 mm stops at the limit of 20", abs(z - 20) < 0.01, "z %.2f" % z)
        check("and says so", "limit" in status.text().lower(), status.text()); shut()
        # the same with a typed Move Z, from the start again
        def typed(box, value):
            field = d.findChild(QtWidgets.QDoubleSpinBox, box)
            field.setFocus(); field.selectAll(); QtTest.QTest.keyClicks(field.lineEdit(), str(value)); pump(400)
        def press():
            button = d.findChild(QtWidgets.QPushButton, "FoamCADCardOk")
            if button.isEnabled(): QtTest.QTest.mouseClick(button, Q.LeftButton); pump(500); _idle()
            return button
        doc.undo(); doc.recompute(); _idle()
        d, status = open_card("R"); typed("FoamCADDragDZ", 60)
        check("typed 60: the card names the limit", "limit" in status.text().lower(), status.text()); press()
        z = R.Placement.Base.z - z0; check("typed 60: the part stops at 20", abs(z - 20) < 0.01, "z %.2f" % z); shut()
        d, status = open_card("B"); b0, n = FoamApp.Vector(B.Placement.Base), doc.UndoCount; typed("FoamCADDragDX", 30); said = status.text(); press()
        check("typed on a fixed part: the card says why", "fixed" in said.lower(), said)
        check("typed on a fixed part: it stays, no undo step", B.Placement.Base.isEqual(b0, 1e-6) and doc.UndoCount == n, tuple(B.Placement.Base)); shut()
        # Drag card, a fixed part
        d, status = open_card("B"); b0 = FoamApp.Vector(B.Placement.Base)
        go(pix(mid(B)), pix(far(B, 30))); pump(500); _idle()
        check("a fixed part: the card says why", "fixed" in status.text().lower(), status.text())
        check("a fixed part stays", B.Placement.Base.isEqual(b0, 1e-6), "%s; %s" % (tuple(B.Placement.Base), status.text())); shut()
        while doc.UndoCount > u: doc.undo()
        doc.recompute(); _idle(); print("   back to z", R.Placement.Base.z - z0, "B", tuple(B.Placement.Base), flush=True)
        # a far lightweight part
        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Asm", targets=["T"]); _idle()
        d, status = open_card("R"); z = R.Placement.Base.z
        go(pix(mid(R)), pix(far(R, 3))); pump(500); _idle(); check("a far lightweight part does not stop a drag", abs(R.Placement.Base.z - z) > 0.5, status.text()); shut()
        # F-6-20: couplings
        def solid(kind, name, **sizes):
            o = doc.addObject("Part::" + kind, name)
            for key, value in sizes.items(): setattr(o, key, value)
        def turn(o): way = o.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0)); return math.degrees(math.atan2(way.y, way.x))
        def off(a, b): return abs((a - b + 180) % 360 - 180)
        for kind in ("RackPinion", "Screw", "Gears"):
            FoamApp.closeDocument(doc.Name); doc = FoamApp.newDocument(kind)
            solid("Cylinder", "Rod", Radius=4, Height=10); solid("Box", "Bar", Length=30, Width=4, Height=10); doc.recompute()
            run("CAD.ASSEMBLY.CREATE", name="Asm")
            other, at = ("Bar", (-15, -8, 0)) if kind == "RackPinion" else ("Rod", (40, 0, 0))
            for n, src, where, fix in (("A", "Rod", (0, 0, 0), True), ("B", "Rod", (0, 0, 0), False), ("C", other, at, True), ("D", other, at, False)):
                cyl(n, src, where, fix)
            join = lambda t, a, b, **k: run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type=t, reference1=a, reference2=b, **k)
            join("Revolute", "A.Face1", "B.Face1"); join("Revolute" if kind == "Gears" else "Slider", "C.Face1", "D.Face1")
            if kind == "RackPinion": join(kind, "D.Face1", "B.Face2", distance=mm(4))
            else: join(kind, "B.Face1", "D.Face1", distance=mm(4 if kind == "Screw" else 20), **({"distance2": mm(5)} if kind == "Gears" else {}))
            for n in {"Rod", other}: doc.getObject(n).ViewObject.Visibility = False
            _idle(); view = FoamGui.activeDocument().activeView(); view.viewFront() if kind == "Screw" else view.viewTop(); view.fitAll(); pump(300)
            viewport = view.graphicsView().viewport(); ratio = viewport.devicePixelRatioF()
            B, D = doc.B, doc.D; c = mid(D); d0 = FoamApp.Vector(D.Placement.Base); u = doc.UndoCount
            mover = "B" if kind == "Gears" else "D"
            d, status = open_card(mover)
            if kind == "Gears": go(pix((3.5, 0, 10)), pix((3.0, 1.8, 10)))
            elif kind == "Screw": go(pix(c), pix((c[0], c[1], c[2] + 1.5)))
            else: go(pix(c), pix((c[0] + 6, c[1], c[2])))
            pump(400); _idle(); told = status.text(); shut()
            slid = D.Placement.Base - d0
            if kind == "Gears": got, want = turn(D), -4 * turn(B)
            elif kind == "Screw": got, want = turn(B), -90 * slid.z
            else: got, want = turn(B), math.degrees(slid.x / 4)
            check("%s by mouse: %s moves" % (kind, mover), (abs(turn(B)) if kind == "Gears" else slid.Length) > 0.5, "%s, B %.2f; %s" % (tuple(slid), turn(B), told))
            check("%s by mouse: its partner follows by the ratio" % kind, off(got, want) < 0.05, "%.3f, want %.3f" % (got, want))
            check("%s by mouse: one undo step takes both back" % kind, doc.UndoCount == u + 1, doc.UndoCount - u)
            doc.undo(); doc.recompute(); _idle()
            check("%s: both back" % kind, abs(turn(B)) < 0.01 and D.Placement.Base.isEqual(d0, 1e-6) and abs(turn(D)) < 0.01, (turn(B), turn(D)))
            d, status = open_card("B"); typed("FoamCADDragAngle", 25); press(); shut()
            slid = D.Placement.Base - d0
            miss = off(turn(D), -100) if kind == "Gears" else abs(slid.z + 25 / 90) if kind == "Screw" else abs(slid.x - math.radians(25) * 4)
            check("%s: a typed turn of 25" % kind, off(turn(B), 25) < 0.02 and miss < 0.02, "B %.3f, D %s %.3f; %s" % (turn(B), tuple(slid), turn(D), status.text() if card() else ""))
    except Exception:
        traceback.print_exc(); print("fixture failed", flush=True); failed += 1
    finally:
        shut_ = card()
        if shut_: shut_.reject()
        FoamApp.closeDocument(doc.Name)
    print("JOINT LIMIT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0
if __name__ in ("__main__", "p38_joint_limit_gui_check"):
    try:
        result = main()
    finally:
        DONE.set()
    sys.exit(result)
