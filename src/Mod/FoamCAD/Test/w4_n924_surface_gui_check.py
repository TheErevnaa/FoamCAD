# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-24: surface to solid through the GUI (real QTest input), with in-process read-back.

Run with ``Distribution/gui_evidence.py --script Test/w4_n924_surface_gui_check.py``.

Oracle: Plan/artifacts/plan015-W4-20261024/N9-24/ORACLE.md (analytic Z(x, y); constants repeated below).
Route per step is recorded in the journey table (journey-gui.json). The ``foamcad`` MCP server did not connect
in this session, so the read-back is in-process (Part shape reads and the read-only facade ops) and is
labelled that way; it is not the MCP route.

Journey: 8 spline curves (Spline tool, typed points) -> guided loft (canvas picks) -> second skin (setup, API)
-> Match (G-continuity seam) -> numeric Continuity + Deviation (Inspect payload) -> Trim (canvas picks) ->
Sew -> Thicken -> upstream Edit Curve -> Export STEP (native file dialog) -> independent re-read.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import json
import math
import os
import tempfile
import subprocess
import sys
import time
import traceback
from pathlib import Path

EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n924_surface_gui_check"))
THICKNESS = 2.0
LIFT = 1.2


def zf(x, y):
    return 20.0 * math.sin(x / 50.0) * math.cos(y / 40.0)


def zx(x, y):
    return 20.0 / 50.0 * math.cos(x / 50.0) * math.cos(y / 40.0)


def zy(x, y):
    return -20.0 / 40.0 * math.sin(x / 50.0) * math.sin(y / 40.0)


def area_oracle(x0, x1, y0, y1, n=200):
    def w(i):
        return 1 if i in (0, n) else (4 if i % 2 else 2)
    hx, hy = (x1 - x0) / n, (y1 - y0) / n
    total = 0.0
    for i in range(n + 1):
        for j in range(n + 1):
            x, y = x0 + i * hx, y0 + j * hy
            total += w(i) * w(j) * math.sqrt(1 + zx(x, y) ** 2 + zy(x, y) ** 2)
    return total * hx * hy / 9.0


def main():
    import FoamApp as App
    import FoamGui as Gui
    import Part
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    V = App.Vector
    Q = QtCore.Qt
    passed = failed = 0
    failed_labels = []
    journey = []
    progress = EVIDENCE / 'gui-progress.log'
    facts = {}

    def note(text):
        try:
            with progress.open('a', encoding='utf8') as handle:
                handle.write('%s %s\n' % (time.strftime('%H:%M:%S'), text))
        except OSError:
            pass

    def check(ok, label):
        nonlocal passed, failed
        note(('PASS ' if ok else 'FAIL ') + label)
        passed += int(bool(ok))
        failed += int(not ok)
        if not ok:
            failed_labels.append(label)
        print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
        return ok

    def record(step, route, oracle, result, evidence):
        journey.append({'step': step, 'route': route, 'oracle': oracle, 'result': result, 'evidence': evidence})
        note('JOURNEY %s | %s | %s | %s' % (step, route, result, evidence))
        try:
            (EVIDENCE / 'journey-gui.json').write_text(json.dumps({'journey': journey, 'facts': facts}, indent=1, default=str),
                                                       encoding='utf8')
        except OSError:
            pass

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        wait_idle()
        Gui.updateGui()

    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    doc = App.newDocument('W4N924')
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    view = Gui.activeDocument().activeView()
    view.viewAxonometric()
    install_history().reconcile(doc, 'W4 N9-24')

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits('QOpenGLWidget'):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits('Gui::View3DInventorViewer'):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        try:
            return found if found is not None and found.isVisible() else None
        except RuntimeError:
            return None

    def objects():
        return [o.Name for o in doc.Objects]

    canvas = None

    def point_of(world):
        cx, cy = view.getPointOnScreen(world)
        ratio = canvas.devicePixelRatioF()
        return QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))

    def canvas_click(world, modifier=Q.NoModifier):
        p = point_of(world)
        QtTest.QTest.mouseMove(canvas, p)
        settle(100)
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, modifier, p)
        settle(300)

    def dismiss_recovery_prompt():
        closed = False
        for table in window.findChildren(QtWidgets.QWidget, 'FoamCADRecoveryCandidates'):
            if not table.isVisible():
                continue
            owner = table.parentWidget()
            while owner is not None and not isinstance(owner, (QtWidgets.QDialog, QtWidgets.QDockWidget)):
                owner = owner.parentWidget()
            if owner is None or owner is window:
                continue
            owner.close()
            closed = True
        for top in _qt_live.top_level_widgets():
            if top is not window and isinstance(top, QtWidgets.QDialog) and top.isVisible() \
                    and top.findChild(QtWidgets.QWidget, 'FoamCADRecoveryCandidates') is not None:
                top.close()
                closed = True
        if closed:
            settle(300)

    def key(widget, k, mod=Q.NoModifier):
        dismiss_recovery_prompt()
        QtTest.QTest.keyClick(widget, k, mod)
        settle(400)

    def clear():
        Gui.Selection.clearSelection()
        settle(100)

    def close_panel():
        d = dock()
        if d is not None and hasattr(d, '_foamcad_close'):
            d._foamcad_close()
            settle(200)

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    if 'Surface' not in labels:
        check(False, 'the ribbon has a Surface tab')
        return 1
    tabs.setCurrentIndex(labels.index('Surface'))
    settle(200)

    routes = {}

    def ribbon(command):
        note('ribbon %s' % command)
        order = [labels.index('Surface')] + [i for i in range(tabs.count()) if i != labels.index('Surface')]
        for index in order:
            holder = tabs.widget(index)
            button = holder.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
            if button is not None:
                tabs.setCurrentIndex(index)
                settle(150)
                if button.isVisible() and button.isEnabled():
                    QtTest.QTest.mouseClick(button, Q.LeftButton)
                    routes[command] = 'button click (tab %s)' % labels[index]
                    settle(500)
                    return True
        for index in range(tabs.count()):
            action = tabs.widget(index).findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
            if action is not None:
                tabs.setCurrentIndex(index)
                settle(150)
                action.trigger()
                routes[command] = 'action.trigger (tab %s)' % labels[index]
                settle(500)
                return True
        routes[command] = 'missing'
        return False

    def field(d, name):
        return d._foamcad_fields[name][0]

    def type_into(widget, text):
        """Click the widget, select all, type, Tab: how a user types a value."""
        QtTest.QTest.mouseClick(widget, Q.LeftButton, Q.NoModifier, widget.rect().center())
        settle(80)
        QtTest.QTest.keyClick(widget, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(widget, text)
        QtTest.QTest.keyClick(widget, Q.Key_Tab)
        settle(250)

    def press_done(d):
        before = set(objects())
        QtTest.QTest.mouseClick(d._foamcad_apply_button, Q.LeftButton)
        settle(900)
        return [n for n in objects() if n not in before]

    def inspect_payload():
        iw = window.findChild(QtWidgets.QDockWidget, 'FoamCADInspect') or None
        for cand in window.findChildren(QtWidgets.QDockWidget):
            if hasattr(cand, '_foamcad_payload') and cand.isVisible():
                return cand._foamcad_payload, cand._foamcad_header.text()
        return None, ''

    def artifact(payload, kind):
        for a in (payload or {}).get('artifacts', []):
            if a.get('kind') == kind:
                return a.get('payload') or {}
        return {}

    def shape(name):
        return doc.getObject(name).Shape

    def dist_to(sh, x, y):
        return Part.Vertex(V(x, y, zf(x, y))).distToShape(sh)[0]

    def create_curve_api(name, pts):
        r = invoke('CAD.CURVE.CREATE', kind='spline', name=name, points=[[mm(c) for c in p] for p in pts])
        return r

    def spline_text(pts):
        return '; '.join('%.6f, %.6f, %.6f' % p for p in pts)

    # ------------------------------------------------------------------ canvas
    # a small seed object keeps the view non-empty so fitAll gives a real canvas before the curves exist
    seed = doc.addObject('Part::Feature', 'Seed')
    seed.Shape = Part.makeBox(1, 1, 1, V(-50, -50, -50))
    doc.recompute()
    view.fitAll()
    settle(800)
    canvas = canvas_widget()
    if not check(canvas is not None, 'a live 3D canvas is available for real picks'):
        return 1
    dismiss_recovery_prompt()

    A_SECTIONS = [(y, [(100.0 * k / 20, float(y), zf(100.0 * k / 20, y)) for k in range(21)]) for y in (0, 20, 40, 60, 80)]
    A_GUIDES = [(x, [(float(x), 80.0 * k / 20, zf(x, 80.0 * k / 20)) for k in range(21)]) for x in (0, 50, 100)]
    gui_curve = {}
    try:
        # ================= S1: eight curves with the Spline tool (typed points) =================
        made_ok = 0
        for tag, items in (('S', A_SECTIONS), ('G', A_GUIDES)):
            for pos, pts in items:
                role = '%s%d' % (tag, pos)
                try:
                    dismiss_recovery_prompt()
                    close_panel()
                    clear()
                    ribbon('FoamCAD_CurveSpline')
                    d = dock()
                    if d is None:
                        check(False, 'Spline %s: the panel opens' % role)
                        continue
                    type_into(field(d, 'points'), spline_text(pts))
                    new = press_done(d)
                    if len(new) == 1 and doc.getObject(new[0]).Shape.Edges:
                        gui_curve[role] = new[0]
                        made_ok += 1
                    else:
                        check(False, 'Spline %s: Done made one curve (new %s, status %r)' % (role, new, d._foamcad_status.text() if dock() else ''))
                    close_panel()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    check(False, 'Spline %s raised' % role)
        check(made_ok == 8, 'S1: all 8 curves made through the Spline panel (%d/8) %s' % (made_ok, gui_curve))
        view.fitAll()
        settle(600)
        endpoints_ok = all(
            abs(shape(gui_curve[r]).Edges[0].valueAt(shape(gui_curve[r]).Edges[0].FirstParameter).x -
                (0 if r.startswith('S') else int(r[1:]))) < 1e-4 for r in gui_curve)
        record('1 Curves: 8 splines (5 sections, 3 guides)', 'GUI real input (ribbon click, typed points, Done click) + in-process read-back',
               '8 curves through the analytic points; first point x == 0 (sections) / x == guide x', 'pass' if made_ok == 8 and endpoints_ok else 'fail',
               'gui-progress.log; %d/8 made' % made_ok)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S1 raised')

    # fallback so the later steps can run when S1 failed
    for tag, items in (('S', A_SECTIONS), ('G', A_GUIDES)):
        for pos, pts in items:
            role = '%s%d' % (tag, pos)
            if role not in gui_curve:
                r = create_curve_api('Fallback_%s' % role, pts)
                gui_curve[role] = r.created[0].identifier
                facts.setdefault('fallback_curves', []).append(role)

    skin_a = None
    # ================= S2: guided loft, canvas picks =================
    try:
        close_panel()
        clear()
        doc.clearUndos()
        before = set(objects())
        undo0 = doc.UndoCount
        ribbon('FoamCAD_Loft')
        d = dock()
        check(d is not None, 'S2: the Loft ribbon click (nothing selected) arms the tool and opens a panel')
        view.fitAll()
        settle(500)
        if d is not None:
            def curve_pt(name, frac):
                e = shape(name).Edges[0]
                return e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * frac)
            # section midpoints are away from every guide crossing (x = 0, 50, 100)
            for y in (0, 20, 40, 60, 80):
                canvas_click(curve_pt(gui_curve['S%d' % y], 0.25))
            radio = dock().findChild(QtWidgets.QRadioButton, 'FoamCADPickTarget_guides')
            check(radio is not None, 'S2: the Loft panel has a Guides pick target')
            if radio is not None:
                QtTest.QTest.mouseClick(radio, Q.LeftButton)
                settle(200)
            for x in (0, 50, 100):
                canvas_click(curve_pt(gui_curve['G%d' % x], 0.1))
            model = getattr(dock(), '_foamcad_picks', None)
            secs = model[0].refs('sections') if model else None
            gds = model[0].refs('guides') if model else None
            note('loft lists sections=%s guides=%s' % (secs, gds))
            check(secs is not None and len(secs) == 5 and gds is not None and len(gds) == 3,
                  'S2: five sections and three guides landed from canvas picks (%s | %s)' % (secs, gds))
            d.raise_()
            key(canvas, Q.Key_Return)
            settle(1500)
            new = [n for n in objects() if n not in before]
            check(len(new) >= 1 and doc.UndoCount == undo0 + 1,
                  'S2: Enter commits once (new %s, undo %d -> %d)' % (new, undo0, doc.UndoCount))
            skin_a = new[-1] if new else None
        if skin_a is None:
            # picks did not land: fall back to the same op with the same curves so the later steps run
            r = _settled(invoke('CAD.LOFT', name='SkinA_fallback', sections=[gui_curve['S%d' % y] for y in (0, 20, 40, 60, 80)],
                       guides=[gui_curve['G%d' % x] for x in (0, 50, 100)]))
            skin_a = r.created[0].identifier if r.succeeded else None
            facts['skin_a_fallback'] = True
        sh = shape(skin_a)
        worst = max(dist_to(sh, x, y) for x in [100 * i / 14 for i in range(15)] for y in [80 * j / 14 for j in range(15)])
        want = area_oracle(0, 100, 0, 80)
        check(sh.isValid() and len(sh.Faces) == 1, 'S2: skin A is one valid face')
        check(worst <= 0.05, 'S2: skin A lies on the analytic surface (worst of 225 points %.4g mm <= 0.05)' % worst)
        check(abs(sh.Area - want) / want <= 0.002, 'S2: skin A area %.2f vs analytic %.2f (0.2 pct)' % (sh.Area, want))
        record('2 Guided skin A (5 sections + 3 guides)', 'GUI real input (ribbon, 8 canvas picks, guides radio, Enter) + in-process read-back'
               if not facts.get('skin_a_fallback') else 'API fallback (canvas picks did not land) + in-process read-back',
               'one Gordon face; worst analytic deviation <= 0.05 mm; area within 0.2 pct of %.2f' % want,
               'pass' if (worst <= 0.05 and abs(sh.Area - want) / want <= 0.002 and not facts.get('skin_a_fallback')) else 'fail',
               'worst %.4g mm, area %.2f' % (worst, sh.Area))
        close_panel()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S2 raised')
    if skin_a is None:
        print('N9-24 GUI: cannot continue without skin A', flush=True)
        return 1

    # ================= S3: skin B (setup through the facade) =================
    try:
        names = {}
        for y in (0, 20, 40, 60, 80):
            pts = [(100.0 + 100.0 * k / 20, float(y), zf(100.0 + 100.0 * k / 20, y)) for k in range(21)]
            names['S%d' % y] = create_curve_api('B_y%d' % y, pts).created[0].identifier
        for x in (100, 150, 200):
            pts = [(float(x), 80.0 * k / 20, zf(x, 80.0 * k / 20)) for k in range(21)]
            names['G%d' % x] = create_curve_api('GB_x%d' % x, pts).created[0].identifier
        r = _settled(invoke('CAD.LOFT', name='SkinB', sections=[names['S%d' % y] for y in (0, 20, 40, 60, 80)],
                   guides=[names['G%d' % x] for x in (100, 150, 200)]))
        skin_b = r.created[0].identifier
        sh = shape(skin_b)
        worst = max(dist_to(sh, 100 + 100 * i / 14, 80 * j / 14) for i in range(15) for j in range(15))
        check(r.succeeded and worst <= 0.05, 'S3: skin B (setup) lies on the analytic surface (%.4g mm)' % worst)
        record('3 Neighbour skin B', 'headless facade (setup, declared)', 'on the analytic surface within 0.05 mm',
               'pass' if worst <= 0.05 else 'fail', 'worst %.4g mm' % worst)
        for o in doc.Objects:
            if o.Name == 'Seed':
                doc.removeObject('Seed')
                break
        for obj in doc.Objects:
            if hasattr(obj, 'Visibility') and obj.Name not in (skin_a, skin_b) and obj.Name in list(gui_curve.values()) + list(names.values()):
                pass
        doc.recompute()
        view.fitAll()
        settle(700)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S3 raised')
        return 1

    def face_point(name, x, y):
        return V(x, y, zf(x, y))

    # ================= S4: Match B to A (default options), then numeric Continuity =================
    match_b = None
    try:
        close_panel()
        clear()
        before = set(objects())
        undo0 = doc.UndoCount
        canvas_click(face_point(skin_b, 135, 30))   # target first (off every curve)
        canvas_click(face_point(skin_a, 35, 30), Q.ShiftModifier)
        sel = [(s.ObjectName, s.SubElementNames) for s in Gui.Selection.getSelectionEx(doc.Name)]
        note('match selection %s' % (sel,))
        check(len(sel) == 2 and sel[0][0] == skin_b and sel[1][0] == skin_a,
              'S4: canvas picks select B then A (%s)' % (sel,))
        ribbon('FoamCAD_SurfaceMatch')
        d = dock()
        check(d is not None, 'S4: the Match panel opens on the two picked faces')
        if d is not None:
            facts['match_defaults'] = {'continuity': field(d, 'continuity').currentText(), 'side': field(d, 'side').currentText()}
            settle(600)
            new = press_done(d)
            facts['match_status'] = d._foamcad_status.text() if dock() else ''
            check(len(new) == 1 and doc.UndoCount == undo0 + 1, 'S4: Match Done commits one new object, one undo step (new %s, status %r)'
                  % (new, facts['match_status']))
            if new:
                match_b = new[0]
        close_panel()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S4 raised')
    use_b = match_b or skin_b
    seam_before = {}

    def read_continuity(first, second):
        r = _settled(invoke('CAD.SURFACE.CONTINUITY', first=first + '.Face1', second=second + '.Face1'))
        rep = next((a.payload for a in r.artifacts if a.kind == 'surface_continuity_report'), {})
        return {'g0_mm': rep.get('g0', {}).get('max_gap_mm'), 'g1_deg': rep.get('g1', {}).get('max_angle_deg'),
                'g2_per_mm': rep.get('g2', {}).get('max_difference_per_mm'),
                'g0': rep.get('g0', {}).get('status'), 'g1': rep.get('g1', {}).get('status'), 'g2': rep.get('g2', {}).get('status')}
    try:
        seam_before = read_continuity(skin_a, skin_b)
        facts['seam_unmatched'] = seam_before
        record('4a Seam A/B before Match (unmatched, independently fitted)', 'in-process read-only facade op (no GUI step)',
               'G0 <= 0.01 mm, G1 <= 0.5 deg (analytic surface is smooth)',
               'pass' if (seam_before['g0_mm'] or 9) <= 0.01 and (seam_before['g1_deg'] or 9) <= 0.5 else 'fail', str(seam_before))
        if match_b:
            seam_after = read_continuity(skin_a, match_b)
            facts['seam_matched'] = seam_after
            check((seam_after['g0_mm'] or 9) <= 0.01 and (seam_after['g1_deg'] or 9) <= 0.5,
                  'S4: after Match the seam reads G0 %s mm, G1 %s deg, G2 %s /mm' % (seam_after['g0_mm'], seam_after['g1_deg'], seam_after['g2_per_mm']))
            record('4b Match B to A (panel defaults: %s)' % facts.get('match_defaults'), 'GUI real input (2 canvas picks, ribbon, Done) + in-process read-back',
                   'seam G0 <= 0.01 mm and G1 <= 0.5 deg; one undo step', 'pass' if (seam_after['g0_mm'] or 9) <= 0.01 and (seam_after['g1_deg'] or 9) <= 0.5 else 'fail',
                   str(seam_after))
        else:
            record('4b Match B to A', 'GUI real input', 'a matched skin', 'fail', 'no object created: %s' % facts.get('match_status'))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S4 read-back raised')

    # ================= S5: numeric Continuity through the GUI (Inspect payload) =================
    try:
        close_panel()
        clear()
        canvas_click(face_point(skin_a, 35, 30))
        canvas_click(face_point(use_b, 135, 30), Q.ShiftModifier)
        ribbon('FoamCAD_SurfaceContinuity')
        d = dock()
        check(d is not None, 'S5: the Continuity panel opens')
        if d is not None:
            QtTest.QTest.mouseClick(d._foamcad_apply_button, Q.LeftButton)
            settle(1500)
            payload, header = inspect_payload()
            rep = artifact(payload, 'surface_continuity_report')
            g0 = rep.get('g0', {}).get('max_gap_mm')
            g1 = rep.get('g1', {}).get('max_angle_deg')
            check(bool(rep) and g0 is not None and g1 is not None,
                  'S5: the Inspect panel shows numeric G0 %s mm / G1 %s deg (not a picture)' % (g0, g1))
            facts['continuity_gui'] = {'g0_mm': g0, 'g1_deg': g1, 'g2': rep.get('g2', {}).get('max_difference_per_mm'), 'header': header[:200]}
            ok = rep and g0 <= 0.01 and g1 <= 0.5
            record('5 Continuity A/B, numbers in the Inspect panel', 'GUI real input (picks, ribbon, Done) + Inspect payload read',
                   'G0 <= 0.01 mm, G1 <= 0.5 deg reported as numbers', 'pass' if ok else 'fail', str(facts['continuity_gui']))
        close_panel()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S5 raised')

    # ================= S6: Deviation tool (known 0.5 mm offset control) =================
    try:
        r = _settled(invoke('CAD.SURFACE.OFFSET', name='SkinAOff', source=skin_a, distance=mm(0.5)))
        ctrl = r.created[0].identifier if r.succeeded else None
        facts['control_offset'] = ctrl
        close_panel()
        clear()
        if ctrl:
            doc.getObject(ctrl).Visibility = False
            doc.getObject(skin_a).Visibility = True
            settle(300)
            # pick the control through the model tree equivalent: select by API since the offset lies 0.5 mm under skin A
            Gui.Selection.addSelection(doc.Name, skin_a, 'Face1')
            Gui.Selection.addSelection(doc.Name, ctrl, 'Face1')
            settle(200)
            ribbon('FoamCAD_SurfaceDeviation')
            d = dock()
            check(d is not None, 'S6: the Deviation panel opens')
            if d is not None:
                QtTest.QTest.mouseClick(d._foamcad_apply_button, Q.LeftButton)
                settle(1500)
                payload, header = inspect_payload()
                rep = artifact(payload, 'surface_deviation_report')
                mx = rep.get('max_mm')
                check(mx is not None and abs(mx - 0.5) <= 0.02, 'S6: Deviation reads %s mm for a known 0.5 mm offset (+/- 0.02)' % mx)
                record('6a Deviation control (A vs A+0.5 mm)', 'selection by API (offset hidden under A) + GUI ribbon/Done + Inspect payload',
                       '0.5 mm +/- 0.02', 'pass' if mx is not None and abs(mx - 0.5) <= 0.02 else 'fail', 'max %s' % mx)
            close_panel()
            doc.removeObject(ctrl)
            doc.recompute()
        pts = [[mm(1 + 98 * i / 9), mm(1 + 78 * j / 9), mm(zf(1 + 98 * i / 9, 1 + 78 * j / 9))] for i in range(10) for j in range(10)]
        r = _settled(invoke('CAD.SURFACE.DEVIATION', target=skin_a, points=pts, tolerance=mm(0.05)))
        rep = next((a.payload for a in r.artifacts if a.kind == 'surface_deviation_report'), {})
        check(rep.get('max_mm') is not None and rep['max_mm'] <= 0.05, 'S6: skin A vs 100 analytic points max %s mm <= 0.05' % rep.get('max_mm'))
        record('6b Deviation vs analytic points', 'in-process read-only facade op (the GUI tool has no point-list reference)',
               'max <= 0.05 mm', 'pass' if rep.get('max_mm') is not None and rep['max_mm'] <= 0.05 else 'fail', 'max %s' % rep.get('max_mm'))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S6 raised')

    # ================= S7: Trim with canvas picks (keep x > 60) =================
    trim_a = None
    try:
        plane = doc.addObject('Part::Feature', 'CutPlane')
        plane.Shape = Part.Face(Part.makePolygon([V(60, -20, -40), V(60, 120, -40), V(60, 120, 40), V(60, -20, 40), V(60, -20, -40)]))
        doc.recompute()
        view.fitAll()
        settle(600)
        close_panel()
        clear()
        before = set(objects())
        undo0 = doc.UndoCount
        canvas_click(face_point(skin_a, 85, 50))
        canvas_click(V(60, 100, 0), Q.ShiftModifier)
        sel = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx(doc.Name)]
        check(len(sel) == 2 and sel[0][0] == skin_a and sel[1][0] == 'CutPlane', 'S7: canvas picks select skin A then the cut plane (%s)' % (sel,))
        ribbon('FoamCAD_SurfaceTrim')
        d = dock()
        check(d is not None, 'S7: the Trim panel opens')
        if d is not None:
            combo = field(d, 'mode')
            idx = combo.findText('Keep picked piece')
            combo.setCurrentIndex(idx)
            settle(300)
            new = press_done(d)
            facts['trim_status'] = d._foamcad_status.text() if dock() else ''
            check(len(new) == 1 and doc.UndoCount == undo0 + 1, 'S7: Trim Done commits one object, one undo step (new %s, %r)' % (new, facts['trim_status']))
            if new:
                trim_a = new[0]
        close_panel()
        if trim_a:
            sh = shape(trim_a)
            want = area_oracle(60, 100, 0, 80)
            ok = sh.isValid() and len(sh.Faces) == 1 and abs(sh.Area - want) / want <= 0.005
            check(ok, 'S7: kept piece is one valid face with area %.2f vs analytic %.2f (0.5 pct)' % (sh.Area, want))
            record('7 Trim A at x = 60, keep the x > 60 piece', 'GUI real input (2 canvas picks, ribbon, Keep mode, Done) + in-process read-back',
                   'one face, area %.2f +/- 0.5 pct' % want, 'pass' if ok else 'fail', 'area %.2f faces %d' % (sh.Area, len(sh.Faces)))
        else:
            record('7 Trim', 'GUI real input', 'one kept face', 'fail', 'no object: %s' % facts.get('trim_status'))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S7 raised')

    # ================= S8: Sew trimmed A + B =================
    sew = None
    try:
        if trim_a:
            doc.getObject(skin_a).Visibility = False
            doc.getObject('CutPlane').Visibility = False
            settle(300)
            close_panel()
            clear()
            before = set(objects())
            undo0 = doc.UndoCount
            canvas_click(face_point(use_b, 135, 30))
            canvas_click(face_point(trim_a, 80, 30), Q.ShiftModifier)
            sel = [s.ObjectName for s in Gui.Selection.getSelectionEx(doc.Name)]
            check(sorted(sel) == sorted([trim_a, use_b]), 'S8: canvas picks select the trimmed A and B (%s)' % sel)
            ribbon('FoamCAD_SurfaceSew')
            d = dock()
            check(d is not None, 'S8: the Sew panel opens')
            if d is not None:
                type_into(field(d, 'tolerance'), '0.05')
                new = press_done(d)
                check(len(new) == 1 and doc.UndoCount == undo0 + 1, 'S8: Sew Done commits one object, one undo step (new %s)' % new)
                if new:
                    sew = new[0]
            close_panel()
            if sew:
                for hidden in (trim_a, use_b, skin_a, skin_b):   # a user hides the sewn sources before picking the result
                    doc.getObject(hidden).Visibility = False
                settle(400)
                sh = shape(sew)
                want = area_oracle(60, 200, 0, 80)
                ok = sh.isValid() and len(sh.Faces) == 2 and len(sh.Shells) == 1 and abs(sh.Area - want) / want <= 0.005
                check(ok, 'S8: sewn shape is one shell of 2 faces, area %.2f vs analytic %.2f (0.5 pct)' % (sh.Area, want))
                record('8 Sew trimmed A + B (tolerance 0.05 typed)', 'GUI real input (2 canvas picks, ribbon, typed tolerance, Done) + in-process read-back',
                       '1 shell, 2 faces, area %.2f +/- 0.5 pct' % want, 'pass' if ok else 'fail', 'area %.2f faces %d shells %d' % (sh.Area, len(sh.Faces), len(sh.Shells)))
            else:
                record('8 Sew', 'GUI real input', '1 shell', 'fail', 'no object')
        else:
            record('8 Sew', 'not done', '1 shell', 'not done', 'no trimmed skin')
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S8 raised')

    # ================= S9: Thicken 2 mm =================
    thick = None
    try:
        if sew:
            doc.getObject(sew).Visibility = True
            settle(300)
            close_panel()
            clear()
            before = set(objects())
            undo0 = doc.UndoCount
            sh = shape(sew)
            canvas_click(face_point(sew, 135, 30))
            canvas_click(face_point(sew, 80, 30), Q.ShiftModifier)
            sel = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx(doc.Name)]
            check(sum(len(s[1]) for s in sel) == 2 and {s[0] for s in sel} == {sew}, 'S9: canvas picks select both faces of the sewn shell (%s)' % (sel,))
            ribbon('FoamCAD_SurfaceThicken')
            d = dock()
            check(d is not None, 'S9: the Thicken panel opens')
            if d is not None:
                type_into(field(d, 'offset1'), '%g' % THICKNESS)
                facts['thicken_offsets'] = (field(d, 'offset1').value() if hasattr(field(d, 'offset1'), 'value') else field(d, 'offset1').text(),
                                            field(d, 'offset2').value() if hasattr(field(d, 'offset2'), 'value') else field(d, 'offset2').text())
                new = press_done(d)
                facts['thicken_status'] = dock()._foamcad_status.text() if dock() else ''  # Done reopens the tool in a new panel
                check(len(new) >= 1 and doc.UndoCount == undo0 + 1, 'S9: Thicken Done commits (new %s, undo %d -> %d, %r)' % (new, undo0, doc.UndoCount, facts['thicken_status']))
                for n in new:
                    if doc.getObject(n).Shape.Solids:
                        thick = n
            close_panel()
            if thick:
                sh = shape(thick)
                want_area = area_oracle(60, 200, 0, 80)
                want_v = THICKNESS * want_area
                vol = abs(sh.Volume)
                ok = sh.isValid() and len(sh.Solids) == 1 and abs(vol - want_v) / want_v <= 0.015
                check(ok, 'S9: valid solid, volume %.1f vs t*area %.1f (1.5 pct)' % (vol, want_v))
                facts['thick'] = thick
                facts['vol_before'] = vol
                record('9 Thicken the sewn shell 2 mm', 'GUI real input (2 canvas picks, ribbon, typed First Offset, Done) + in-process read-back',
                       'solid, volume = 2 * analytic area %.1f +/- 1.5 pct' % want_v, 'pass' if ok else 'fail', 'volume %.1f solids %d' % (vol, len(sh.Solids)))
            else:
                record('9 Thicken', 'GUI real input', 'solid', 'fail', 'no solid made: %s' % facts.get('thicken_status'))
        else:
            record('9 Thicken', 'not done', 'solid', 'not done', 'no sewn shell')
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S9 raised')

    # ================= S10: upstream change with Edit Curve =================
    try:
        if thick:
            sec40 = gui_curve['S40']
            sig = {n: (round(shape(n).Area, 4), round(shape(n).Volume, 4)) for n in (skin_a, trim_a, sew, thick)}
            close_panel()
            clear()
            canvas_click(shape(sec40).Edges[0].valueAt(shape(sec40).Edges[0].FirstParameter + 0.5 * (shape(sec40).Edges[0].LastParameter - shape(sec40).Edges[0].FirstParameter) * 0.2))
            sel = [(s.ObjectName) for s in Gui.Selection.getSelectionEx(doc.Name)]
            check(sel == [sec40], 'S10: canvas pick selects section S40 (%s)' % sel)
            undo0 = doc.UndoCount
            ribbon('FoamCAD_EditCurve')
            d = dock()
            check(d is not None, 'S10: the Edit Curve panel opens')
            if d is not None:
                type_into(field(d, 'poles'), '18')
                type_into(field(d, 'dz'), '%g' % LIFT)
                settle(500)
                before = {n: shape(n).hashCode() for n in (thick,)}
                QtTest.QTest.mouseClick(d._foamcad_apply_button, Q.LeftButton)
                settle(2500)
                facts['edit_status'] = d._foamcad_status.text() if dock() else ''
                close_panel()
                new_sig = {n: (round(shape(n).Area, 4), round(shape(n).Volume, 4)) for n in (skin_a, trim_a, sew, thick)}
                moved = {n: new_sig[n] != sig[n] for n in sig}
                check(doc.UndoCount == undo0 + 1, 'S10: Edit Curve Done is one undo step (%d -> %d, %r)' % (undo0, doc.UndoCount, facts['edit_status']))
                check(all(moved.values()), 'S10: skin A, trim, sew and thicken all recomputed (changed: %s)' % moved)
                new_vol = abs(shape(thick).Volume)
                new_area = shape(sew).Area
                ratio = new_vol / (THICKNESS * new_area)
                ratio0 = facts['vol_before'] / (THICKNESS * area_oracle(60, 200, 0, 80))
                check(abs(ratio - ratio0) < 0.002, 'S10: thickness still 2 mm: volume/(t*area) %.5f vs %.5f' % (ratio, ratio0))
                gap = Part.Vertex(shape(trim_a).Faces[0].valueAt(*[0.5 * (a + b) for a, b in zip(shape(trim_a).Faces[0].ParameterRange[0::2], shape(trim_a).Faces[0].ParameterRange[1::2])])).distToShape(shape(thick))[0]
                check(gap <= 0.05, 'S10: a point of the NEW trimmed skin lies on the thickened solid (%.3g mm)' % gap)
                e = shape(sec40).Edges[0]
                sec_gap = max(Part.Vertex(e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * k / 100)).distToShape(shape(skin_a))[0] for k in range(101))
                facts['edit_section_gap_mm'] = sec_gap
                bug1841 = check(sec_gap <= 0.02, 'S10: BUG-1841: the edited section still lies on the recomputed skin (%.4g mm <= 0.02)' % sec_gap)
                facts['vol_after'] = new_vol
                ok = all(moved.values()) and abs(ratio - ratio0) < 0.002 and gap <= 0.05
                record('10 Upstream change: Edit Curve pole 18 of section y=40, +%g mm' % LIFT,
                       'GUI real input (canvas pick, ribbon, typed pole and Move Z, Done) + in-process read-back',
                       'whole chain recomputes; thickness 2 mm; new skin on the solid; edited section on the skin <= 0.02 mm',
                       'pass' if ok and bug1841 else ('partly' if ok else 'fail'),
                       'volume %.1f -> %.1f; section-to-skin gap %.4g mm (BUG-1841)' % (facts['vol_before'], new_vol, sec_gap))
        else:
            record('10 Upstream change', 'not done', 'chain recomputes', 'not done', 'no thickened solid')
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S10 raised')

    # ================= S11: Export STEP through the native file dialog =================
    step = EVIDENCE / 'surface_to_solid.step'
    try:
        if thick:
            if step.exists():
                step.unlink()
            for sidecar in EVIDENCE.glob('surface_to_solid.step.*'):
                sidecar.unlink()
            close_panel()
            clear()
            facts['visibility_before_export'] = {o.Name: bool(o.Visibility) for o in doc.Objects if getattr(o, 'Shape', None) is not None and o.Shape.Faces}
            note('visibility before export %s' % facts['visibility_before_export'])
            canvas_click(shape(thick).Faces[0].CenterOfMass)
            # H-12 / BUG-1843: the native OS file dialog cannot be driven in-process, so the supported
            # injectable path (Gui/commands_export.inject_path) answers it; the ribbon click and the options-panel
            # Done click stay real input.
            from Gui import commands_export  # noqa: PLC0415
            commands_export.inject_path(os.path.normpath(str(step)), 'STEP (*.step *.stp)')
            # A6-23 (BUG-1843 R4-B): Export itself writes at once with the last options; the options panel is
            # "Export with Options..." in the Export button's menu, clicked here with the mouse.
            for index in range(tabs.count()):
                button = tabs.widget(index).findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_Export')
                if button is not None:
                    tabs.setCurrentIndex(index)
                    settle(150)
                    menu = button.menu() if button.isVisible() and button.isEnabled() else None
                    entry = next((a for a in (menu.actions() if menu is not None else ())
                                  if a.objectName() == 'FoamCADRibbonMenu_FoamCAD_ExportWithOptions'), None)
                    if entry is not None:
                        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
                        settle(300)
                        QtTest.QTest.mouseClick(menu, Q.LeftButton, Q.NoModifier, menu.actionGeometry(entry).center())
                    else:
                        note('S11: no Export with Options entry in the Export menu')
                    break
            settle(1500)
            d = dock()
            check(d is not None, 'S11: the Export options panel opens (path supplied through inject_path)')
            if d is not None:
                note('export panel fields %s' % sorted(d._foamcad_fields))
                if 'overwrite' in d._foamcad_fields:
                    field(d, 'overwrite').setChecked(True)
                QtTest.QTest.mouseClick(d._foamcad_apply_button, Q.LeftButton)
                settle(4000)
                facts['export_status'] = d._foamcad_status.text() if dock() else ''
                note('export status: %s' % facts['export_status'])
            close_panel()
            exists = step.exists()
            export_route = 'GUI real input (ribbon Export click, injected file path, panel Done click)'
            check(exists, 'S11: the STEP file was written (%s)' % step)
            if exists:
                text = step.read_text(encoding='utf8', errors='replace')
                faces_in = len(shape(thick).Faces)
                adv = text.count('ADVANCED_FACE(')
                check(adv == faces_in, 'S11: STEP text ADVANCED_FACE %d == in-session faces %d' % (adv, faces_in))
                code = ("import Part; s=Part.read(r'%s'); print('RB', len(s.Solids), s.Volume, s.isValid(), len(s.Faces))" % str(step))
                exe = str(Path(sys.executable).with_name('FoamCADCmd.exe')) if Path(sys.executable).with_name('FoamCADCmd.exe').exists() \
                    else str(Path(App.getHomePath()) / 'bin' / 'FoamCADCmd.exe')
                p = subprocess.run([exe, '-c', code], capture_output=True, text=True, timeout=300)
                line = next((l for l in p.stdout.splitlines() if l.startswith('RB ')), '')
                note('separate process: %s' % (line or p.stdout[-200:] + p.stderr[-200:]))
                ok = False
                if line:
                    _, n, v, valid, nf = line.split()
                    cur = abs(shape(thick).Volume)
                    ok = int(n) == 1 and abs(abs(float(v)) - cur) / cur <= 0.005 and valid == 'True' and int(nf) == faces_in
                    check(ok, 'S11: separate-process re-read: 1 solid, volume %.1f vs %.1f (0.5 pct), %s faces %d' % (float(v), cur, valid, int(nf)))
                else:
                    check(False, 'S11: the separate-process reader ran')
                record('11 Export STEP, re-read independently', export_route + ' + separate-process FoamCADCmd re-read + STEP text parse',
                       '1 solid, volume within 0.5 pct, ADVANCED_FACE == face count', 'pass' if ok and adv == faces_in else 'fail',
                       'file %s, ADVANCED_FACE %d, reread %s' % (step.name, adv, line))
            else:
                record('11 Export STEP', 'GUI real input', 'file written and re-read', 'fail', 'file not written (dialog handled=%s)' % handled['done'])
        else:
            record('11 Export STEP', 'not done', 'file written', 'not done', 'no solid')
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'S11 raised')

    # ================= undo/redo of the last committed model step =================
    try:
        if thick and doc.UndoCount:
            n0 = len(objects())
            clear()
            key(canvas, Q.Key_Z, Q.ControlModifier)
            key(canvas, Q.Key_Y, Q.ControlModifier)
            check(len(objects()) == n0 and thick in objects() and abs(shape(thick).Volume) > 1000,
                  'Ctrl+Z then Ctrl+Y in the canvas leaves the model as it was (%d objects, solid volume %.1f)' % (len(objects()), abs(shape(thick).Volume)))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'undo/redo raised')

    close_panel()
    facts['routes'] = routes
    try:
        (EVIDENCE / 'journey-gui.json').write_text(json.dumps({'journey': journey, 'facts': facts}, indent=1, default=str), encoding='utf8')
        App.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass
    settle()
    print('ROUTES: %s' % routes, flush=True)
    print('N9-24 GUI: %d pass, %d fail' % (passed, failed), flush=True)
    for label in failed_labels:
        print('  - ' + label, flush=True)
    return 1 if failed else 0


if __name__ in ('__main__', 'w4_n924_surface_gui_check'):
    sys.exit(_settled(main()))
