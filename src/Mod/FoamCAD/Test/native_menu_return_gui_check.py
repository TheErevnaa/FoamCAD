# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-016 5.1 (BUG-1235), the way back from the stock menu.

With FoamCAD's right-click menu switched off, a real right-click on the 3D canvas
opens FoamCAD's stock menu. That menu must carry "Use FoamCAD menu"; choosing it
must make the next right-click open FoamCAD's menu again. With FoamCAD's menu on,
the stock-only entry must not appear.
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import input_context

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def rows(menu):
        out = []
        for action in menu.actions():
            if not action.isSeparator():
                out.append(action.text().replace("&", ""))
            if action.menu() is not None:
                out += rows(action.menu())
        return out

    doc = FoamApp.newDocument("native_menu_return")
    original = input_context.viewport_context_actions_enabled()
    try:
        FoamApp.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(20, 20, 20)
        doc.recompute()
        view.viewAxonometric()
        view.fitAll()
        settle(1200)
        canvas = None
        for w in window.findChildren(QtWidgets.QWidget):
            if w.isVisible() and (w.inherits("QOpenGLWidget") or w.inherits("QGLWidget")):
                p = w.parentWidget()
                while p is not None and not p.inherits("Gui::View3DInventorViewer"):
                    p = p.parentWidget()
                if p is not None:
                    canvas = w
                    break
        check("3D canvas found", canvas is not None)
        point = QtCore.QPoint(canvas.width() - 40, canvas.height() - 40)  # empty corner

        def right_click():
            """Real right-click; returns (popup rows, popup) read while the menu is open."""
            seen = {}

            def read(popup):
                seen["rows"] = rows(popup)
                action = {a.text().replace("&", ""): a for a in popup.actions()}.get(right_click.choose)
                if action is not None:
                    action.trigger()
                popup.close()

            class Shown(QtCore.QObject):
                """The menu is taken as it is shown: another program's window coming to the front closes it at once."""
                def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                    if (event.type() == QtCore.QEvent.Show and isinstance(watched, QtWidgets.QMenu)
                            and "popup" not in seen):
                        seen["popup"] = watched
                        QtCore.QTimer.singleShot(0, lambda: read(watched))
                    return False

            shown = Shown()
            app.installEventFilter(shown)
            QtTest.QTest.mouseClick(canvas, QtCore.Qt.RightButton, QtCore.Qt.NoModifier, point)
            end = time.time() + 10.0
            while "rows" not in seen and time.time() < end:
                settle(100)
            app.removeEventFilter(shown)
            settle(800)
            return seen.get("rows")

        right_click.choose = None

        # 1. FoamCAD menu on: the stock-only entry is absent.
        input_context.set_viewport_context_actions(True)
        on_rows = right_click()
        print("FoamCAD menu rows: %s" % (on_rows,), flush=True)
        check("FoamCAD menu opens (has Pointer help)", bool(on_rows) and "Pointer help…" in on_rows)
        check("FoamCAD menu does not offer 'Use FoamCAD menu'", "Use FoamCAD menu" not in (on_rows or []))

        # 2. Native menu on: the stock menu carries the way back.
        input_context.set_viewport_context_actions(False)
        off_rows = right_click()
        print("Stock menu rows: %s" % (off_rows,), flush=True)
        check("stock menu opens (no FoamCAD Pointer help)", bool(off_rows) and "Pointer help…" not in off_rows)
        check("stock menu offers 'Use FoamCAD menu'", "Use FoamCAD menu" in (off_rows or []))

        # 3. Choosing it flips the preference and the next right-click is FoamCAD's.
        right_click.choose = "Use FoamCAD menu"
        right_click()
        right_click.choose = None
        check("choosing 'Use FoamCAD menu' turns the preference back on",
              input_context.viewport_context_actions_enabled() is True)
        again = right_click()
        check("next right-click opens FoamCAD's menu (%s)" % ((again or [])[:3],),
              bool(again) and "Pointer help…" in again)
    except Exception:
        traceback.print_exc()
        check("GUI check completes without exception", False)
    finally:
        input_context.set_viewport_context_actions(original)
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("NATIVE MENU RETURN GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "native_menu_return_gui_check"):
    sys.exit(main())
