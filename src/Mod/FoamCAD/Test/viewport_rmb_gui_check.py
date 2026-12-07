# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-016 wave V1, canvas events, with real QTest mouse input.

* section 3.1  right-click acts on what is under the pointer (replace / keep / filter / link path);
* Q5a          each navigation style's right-drag and chords behave exactly as with FoamCAD's filter
               switched off, and a right-drag never opens a menu;
* section 4.4  Shift+click adds and never removes; Ctrl still toggles; Shift+drag from blank is FoamCAD's.

    python Distribution/gui_evidence.py --script Test/viewport_rmb_gui_check.py --timeout 600

Budget (BUG-3041): 166 rows measured 300 s alone on 2026-11-22.
"""
import json
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    from viewport_fixture import Counter, Fixture
    from Gui import gestures, statusbar

    out = Path(os.environ.get("FOAMCAD_V1_OUT") or
               os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-viewport_rmb_gui_check"))
    counts = Counter("V1 RMB/SHIFT GUI")
    ck = counts.check
    fx = Fixture("v1_rmb")
    Q = QtCore.Qt
    record = {}
    try:
        gestures.install_gestures()
        statusbar.install_statusbar()  # the selection observer (filter, Body promotion) lives here
        ck("canvas found", fx.canvas is not None)
        view = fx.view
        pref = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
        pref.SetBool("ViewportContextActions", True)
        view.setNavigationType("Gui::CADNavigationStyle")
        fx.settle(10)
        statusbar.set_selection_filter("Smart")

        bx = fx.faces_of("Box")
        cy = fx.faces_of("Cyl")
        ln = fx.faces_of("Lnk")
        ck("fixture exposes Box/Cyl/Lnk faces", len(bx) >= 3 and len(cy) >= 1 and len(ln) >= 1,
           "box=%s cyl=%s lnk=%s" % (bx, cy, ln))
        pa, pb, pc = (fx.face_point("Box", n) for n in bx[:3])
        pcyl = fx.face_point("Cyl", cy[0])
        plnk = fx.face_point("Lnk", ln[0])

        # ---------------------------------------------------- 3.1 right-click targets
        fx.clear()
        fx.settle(10)
        rows = fx.right_click_menu(pa, delay=1800)  # the first popup of a run is slow to build
        if rows is None:  # the very first popup of a run can miss its capture window
            fx.clear()
            rows = fx.right_click_menu(pa, delay=1800)
        record["rmb_unselected_face"] = rows
        ck("RMB on an unselected face selects that face: %s" % fx.selection(),
           fx.selection() == ["Box[Face%d]" % bx[0]])
        ck("... and the menu is for that face", bool(rows) and rows[0].startswith("Face: Box"), (rows or [None])[0])

        fx.select("Box.Face%d" % bx[1])
        rows = fx.right_click_menu(pcyl)
        ck("RMB on a face of another body replaces the selection: %s" % fx.selection(),
           fx.selection() == ["Cyl[Face%d]" % cy[0]])

        fx.select("Box", "Cyl")
        rows = fx.right_click_menu(pa)
        ck("RMB on a face of one of two selected bodies keeps both: %s" % fx.selection(),
           sorted(fx.selection()) == ["Box[WHOLE]", "Cyl[WHOLE]"])

        fx.select("Box.Face%d" % bx[0], "Box.Face%d" % bx[1])
        fx.right_click_menu(pb)
        ck("RMB on an already selected face keeps the whole face selection: %s" % fx.selection(),
           fx.selection() == ["Box[Face%d,Face%d]" % tuple(sorted(bx[:2]))])

        fx.select("Box.Face%d" % bx[0])
        statusbar.set_selection_filter("Edge")
        fx.settle()
        fx.right_click_menu(pcyl)
        ck("a filter-rejected RMB hit keeps the selection: %s" % fx.selection(),
           fx.selection() == ["Box[Face%d]" % bx[0]])
        said = fx.prompt() or fx.window.statusBar().currentMessage()
        ck("... and says so in the prompt: %r" % said, "rejected" in said)
        statusbar.set_selection_filter("Body")
        fx.settle()
        fx.clear()
        fx.right_click_menu(pa)
        ck("Body filter: RMB on a face selects the whole body: %s" % fx.selection(), fx.selection() == ["Box[WHOLE]"])
        statusbar.set_selection_filter("Smart")
        fx.settle()

        fx.clear()
        fx.right_click_menu(plnk)
        sel = fx.selection_items()
        ck("RMB on a face inside a component selects it through its link path: %s" % sel,
           len(sel) == 1 and sel[0][0] == "Comp" and sel[0][1].startswith("Lnk."))
        fx.right_click_menu(plnk)
        ck("RMB again on the same link face keeps it: %s" % fx.selection_items(), fx.selection_items() == sel)

        fx.select("Box.Face%d" % bx[0])
        rows = fx.right_click_menu(fx.blank_point())
        ck("RMB on empty space keeps the selection: %s" % fx.selection(), fx.selection() == ["Box[Face%d]" % bx[0]])

        # picked at the release point, and not after a drag
        fx.clear()
        menus = []
        orig = gestures.show_viewport_context_menu
        gestures.show_viewport_context_menu = lambda *a, **k: menus.append(a)
        try:
            fx.right_drag(pa, QtCore.QPoint(pa.x() + 40, pa.y() + 30))
        finally:
            gestures.show_viewport_context_menu = orig
        ck("a right-drag in CAD style opens no menu", not menus)

        # ------------------------------------------------- Q5a styles: right-drag and chords
        def project():
            a = view.getPointOnScreen(FoamApp.Vector(0, 0, 0))
            b = view.getPointOnScreen(FoamApp.Vector(20, 20, 20))
            return a, b, view.getCameraOrientation().Q

        def classify(b0, b1):
            (a0, c0, q0), (a1, c1, q1) = b0, b1
            if max(abs(x - y) for x, y in zip(q0, q1)) > 1e-3:
                return "orbit"
            d0 = ((a0[0] - c0[0]) ** 2 + (a0[1] - c0[1]) ** 2) ** 0.5
            d1 = ((a1[0] - c1[0]) ** 2 + (a1[1] - c1[1]) ** 2) ** 0.5
            if abs(d1 - d0) > 0.02 * max(d0, 1):
                return "zoom"
            if ((a0[0] - a1[0]) ** 2 + (a0[1] - a1[1]) ** 2) ** 0.5 > 3:
                return "pan"
            return "none"

        w, h = fx.canvas.width(), fx.canvas.height()
        p0 = QtCore.QPoint(int(w * 0.30), int(h * 0.75))
        L, R, M = Q.LeftButton, Q.RightButton, Q.MiddleButton
        test = QtTest.QTest
        popups = []

        def kill_popup():
            pop = fx.app.activePopupWidget()
            if pop is not None:
                popups.append(1)
                pop.close()
        killer = QtCore.QTimer(fx.window)
        killer.setInterval(60)
        killer.timeout.connect(kill_popup)
        killer.start()
        menus.clear()
        gestures.show_viewport_context_menu = lambda *a, **k: menus.append(a)

        def hold(buttons, mod=Q.NoModifier, dx=80, dy=50):
            for b in buttons:
                test.mousePress(fx.canvas, b, mod, p0)
                test.qWait(30)
            for i in range(1, 9):
                test.mouseMove(fx.canvas, p0 + QtCore.QPoint(dx * i // 8, dy * i // 8))
                test.qWait(25)
            end = p0 + QtCore.QPoint(dx, dy)
            for b in reversed(buttons):
                test.mouseRelease(fx.canvas, b, mod, end)
                test.qWait(30)
            fx.settle(20)
            test.qWait(250)

        def tap():
            test.mouseClick(fx.canvas, R, Q.NoModifier, p0)
            fx.settle(20)
            test.qWait(300)

        gesture_set = [
            ("rmb_drag", lambda: hold([R])), ("ctrl_rmb_drag", lambda: hold([R], Q.ControlModifier)),
            ("shift_rmb_drag", lambda: hold([R], Q.ShiftModifier)), ("alt_rmb_drag", lambda: hold([R], Q.AltModifier)),
            ("mmb_drag", lambda: hold([M])), ("lmb_then_rmb", lambda: hold([L, R])),
            ("rmb_then_lmb", lambda: hold([R, L])), ("mmb_then_rmb", lambda: hold([M, R])),
            ("rmb_then_mmb", lambda: hold([R, M])),
        ]

        def run(fn):
            # a fresh style object (switch away and back): no spin or held-key state from the last run
            other = "Gui::BlenderNavigationStyle" if "CAD" in current_style[0] else "Gui::CADNavigationStyle"
            view.setNavigationType(other)
            view.setNavigationType(current_style[0])
            fx.settle(5)
            view.viewAxonometric()
            view.fitAll()
            fx.settle(20)
            test.qWait(150)
            menus.clear()
            popups.clear()
            before = project()
            fn()
            return classify(before, project()), bool(menus), bool(popups)

        current_style = [""]
        styles = [s for s in view.listNavigationTypes() if "NavigationStyle" in s]
        record["styles"] = {}
        original = view.getNavigationType()
        try:
            for style in styles:
                current_style[0] = style
                view.setNavigationType(style)
                fx.settle(10)
                owned = gestures.rmb_owned(style)
                record["styles"][style] = {"owned": owned}
                for name, fn in gesture_set:
                    pref.SetBool("ViewportContextActions", False)
                    ref, _, _ = run(fn)
                    pref.SetBool("ViewportContextActions", True)
                    got, menu, _ = run(fn)
                    attempts = 1
                    # Modifier+right drags are passed through untouched by the filter (it returns False on
                    # any modifier); their camera result still carries FoamCAD's own spin/inertia state, so
                    # a mismatch there is re-measured up to twice before it counts.
                    while got != ref and name.split("_")[0] in ("ctrl", "shift", "alt") and attempts < 3:
                        test.qWait(600)
                        got, menu, _ = run(fn)
                        attempts += 1
                    if attempts > 1:
                        record["styles"][style].setdefault("retries", {})[name] = attempts
                    record["styles"][style][name] = {"stock": ref, "ours": got, "menu": menu}
                    ck("%s %s: navigation unchanged by FoamCAD (%s)" % (style, name, ref), got == ref,
                       "stock=%s ours=%s" % (ref, got))
                    if name == "rmb_drag":
                        ck("%s: a right-drag opens no FoamCAD menu" % style, not menu)
                pref.SetBool("ViewportContextActions", True)
                _, menu, stock_popup = run(tap)
                record["styles"][style]["rmb_tap"] = {"foamcad_menu": menu, "stock_popup": stock_popup}
                if owned:
                    ck("%s: a right click opens FoamCAD's menu" % style, menu and not stock_popup)
                else:
                    ck("%s: right button left to FoamCAD (no FoamCAD menu on tap)" % style, not menu)
        finally:
            pref.SetBool("ViewportContextActions", True)
            view.setNavigationType(original)
            killer.stop()
            gestures.show_viewport_context_menu = orig
        view.viewAxonometric()
        view.fitAll()
        fx.settle(30)

        # ------------------------------------------------------------- 4.4 Shift
        fx._points = None
        bx = fx.faces_of("Box")
        pa, pb, pc = (fx.face_point("Box", n) for n in bx[:3])
        pcyl = fx.face_point("Cyl", fx.faces_of("Cyl")[0])
        fx.clear()
        fx.left_click(pa)
        fx.wait(700)
        fx.shift_click(pb)
        fx.wait(700)
        two = fx.selection()
        ck("Shift+click adds a second face: %s" % two, two == ["Box[Face%d,Face%d]" % tuple(sorted(bx[:2]))])
        fx.shift_click(pb)
        fx.wait(700)
        ck("Shift+click on a selected face does not remove it: %s" % fx.selection(), fx.selection() == two)
        fx.shift_click(pcyl)
        fx.wait(700)
        ck("Shift+click a face of another body adds it: %s" % fx.selection(), len(fx.selection()) == 2)
        fx.ctrl_click(pc)
        fx.wait(700)
        n_ctrl = fx.selection()
        fx.ctrl_click(pc)
        fx.wait(700)
        ck("Ctrl+click still toggles: %s -> %s" % (n_ctrl, fx.selection()), n_ctrl != fx.selection())
        depth = fx.undo_depth()
        statusbar.set_selection_filter("Body")
        fx.settle()
        fx.clear()
        fx.shift_click(pa)
        fx.wait(700)
        ck("Body filter + Shift+click adds the whole body: %s" % fx.selection(), fx.selection() == ["Box[WHOLE]"])
        statusbar.set_selection_filter("Smart")
        fx.settle()
        ck("Shift selection added no undo step", fx.undo_depth() == depth)
        fx.clear()
        fx.shift_click(fx.blank_point())
        fx.wait(500)
        ck("Shift+click on blank canvas leaves FoamCAD's behaviour (nothing selected): %s" % fx.selection(),
           fx.selection() == [])
        # stuck-state guard: a plain click right after still selects
        fx.left_click(pa)
        fx.wait(700)
        ck("a plain click after Shift+click selects normally: %s" % fx.selection(), len(fx.selection()) == 1)

        # ------------------------------------------- BUG-1237 double / triple click
        # QTest's presses are 503 ms apart, so the double-click interval is raised for them.
        from PySide6 import QtWidgets
        app = QtWidgets.QApplication.instance()
        old_interval = app.doubleClickInterval()
        app.setDoubleClickInterval(2500)
        try:
            fx.left_click(fx.blank_point())  # break the click chain left by the click before
            fx.clear()
            fx.left_click(pa)
            fx.left_click(pa)
            fx.wait(700)
            ck("BUG-1237 double-click on a face runs Select Tangent, not the native whole-body promotion: %s"
               % fx.selection(), fx.selection() == ["Box[Face%d]" % bx[0]])
            fx.left_click(pa)
            fx.wait(700)
            ck("BUG-1237 a third click selects the whole body: %s" % fx.selection(),
               fx.selection() == ["Box[WHOLE]"])
        finally:
            app.setDoubleClickInterval(old_interval)
        # Select Tangent opens the Inspect panel, which resizes the canvas: re-measure the points.
        fx.settle(30)
        fx._points = None
        pa, pb, pc = (fx.face_point("Box", n) for n in bx[:3])
        pcyl = fx.face_point("Cyl", fx.faces_of("Cyl")[0])
        fx.left_click(fx.blank_point())
        fx.clear()
        fx.left_click(pa)
        fx.wait(700)
        ck("a later single click is a single click again: %s" % fx.selection(),
           fx.selection() == ["Box[Face%d]" % bx[0]])

        # ------------------------------------------------ F5 / F6 while a face focus is active
        from Gui import commands_focus, face_focus
        fx.clear()
        fx.select("Box.Face%d" % bx[0])
        ok, text = commands_focus.start_focus()
        fx.clear()
        fx.settle(20)
        try:
            ck("focus started on Box.Face%d: %s" % (bx[0], text), ok and face_focus.active())
            n1 = "Face%d" % bx[1]
            ck("a second Box face is ghosted", face_focus.is_ghosted(fx.doc.Name, "Box", n1))
        finally:
            face_focus.state().exit_focus()
            fx.settle(20)
        # F5: G-FT failed, so focus draws no ghosted face and a hidden face cannot be clicked
        # (BUG-1303, Limit). Shift/Ctrl edit the focus with faces that are still drawn: a part
        # outside a part-scoped focus (F4).
        cyl_face = "Face%d" % fx.faces_of("Cyl")[0]
        fx.clear()
        fx.select("Box.Face%d" % bx[0])
        ok, text = commands_focus.start_focus(scope=face_focus.SCOPE_PART)
        fx.clear()
        fx.settle(20)
        try:
            ck("part-scoped focus on Box.Face%d leaves Cyl drawn: %s" % (bx[0], text),
               ok and face_focus.state().counts() == (1, 1))
            fx.shift_click(pcyl)
            fx.wait(700)
            ck("F5 Shift+click adds the Cyl face to the focus: %s" % face_focus.state().summary(),
               face_focus.state().counts() == (2, 2) and not face_focus.is_ghosted(fx.doc.Name, "Cyl", cyl_face))
            ck("... and does not select it: %s" % fx.selection(), fx.selection() == [])
            fx.ctrl_click(pcyl)
            fx.wait(700)
            ck("F5 Ctrl+click removes it from the focus again: %s" % face_focus.state().summary(),
               face_focus.state().counts() == (1, 1))
        finally:
            face_focus.state().exit_focus()
            fx.settle(20)
        fx.clear()
        fx.select("Box.Face%d" % bx[0])
        ok, text = commands_focus.start_focus()
        fx.clear()
        fx.settle(20)
        try:
            fx.left_click(pcyl)
            fx.wait(700)
            ck("F6 a plain click on a ghosted face selects nothing: %s" % fx.selection(), fx.selection() == [])
            fx.left_click(pa)
            fx.wait(700)
            ck("a plain click on a focused face selects it: %s" % fx.selection(),
               fx.selection() == ["Box[Face%d]" % bx[0]])
        finally:
            face_focus.state().exit_focus()
            fx.settle(20)
        fx.left_click(pcyl)
        fx.wait(700)
        ck("after leaving focus a click on that face selects it again: %s" % fx.selection(),
           len(fx.selection()) == 1)
    except Exception:
        traceback.print_exc()
        ck("check ran without an exception", False)
    finally:
        try:
            statusbar.set_selection_filter("Smart")
            FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").SetBool("ViewportContextActions", True)
        except Exception:  # noqa: BLE001
            pass
        fx.close()
        try:
            (out / "rmb_gui_record.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return counts.finish()


if __name__ in ("__main__", "viewport_rmb_gui_check"):
    sys.exit(main())
