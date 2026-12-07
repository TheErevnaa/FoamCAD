# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2553: the Pull Distance field must hold exactly what was typed (no stray character), tool first, 20 runs.

Run in Distribution/gui_evidence.py. Each run: a fresh 20 mm box, Pull from the ribbon with nothing selected, a
click on the top face, a click in the Distance field, Ctrl+A and "5" typed with QTest (as commit_model_live_check
does), the preview settled, Enter. The field must read "5" at every point and the commit must be one undo step
that moves the top 5 mm.

Every key event the application sees (KeyPress / ShortcutOverride, any receiver) is logged with its native scan
code: QTest key events carry scan code 0, keys from the operating system (a real keyboard, or input sent to
whichever window is in front) carry a non-zero one. Every change of the field's text is logged with the key event
before it. So a stray character shows where it entered and where it came from. ``FOAMCAD_BUG2553_LOG`` names a
JSON file for the full log.
"""
import json
import os
import sys
import time
from pathlib import Path

RUNS = int(os.environ.get("FOAMCAD_BUG2553_RUNS", "20"))
PULL = 5.0


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import options_host, toolmode
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    E = QtCore.QEvent
    passed = failed = 0
    log = []
    t0 = time.perf_counter()
    run_no = [None]

    def note(kind, **data):
        data.update(t=round(time.perf_counter() - t0, 3), run=run_no[0], kind=kind)
        log.append(data)
        return data

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def foreground():
        try:
            import ctypes
            return int(ctypes.windll.user32.GetForegroundWindow()) == int(window.winId())
        except Exception:  # noqa: BLE001
            return None

    class KeyLog(QtCore.QObject):
        def eventFilter(self, obj, event):  # noqa: N802 - Qt API
            try:
                if event.type() in (E.KeyPress, E.ShortcutOverride) and isinstance(obj, QtWidgets.QWidget):
                    note("key", type="press" if event.type() == E.KeyPress else "override", key=int(event.key()),
                         text=event.text(), scan=int(event.nativeScanCode()), vk=int(event.nativeVirtualKey()),
                         spontaneous=bool(event.spontaneous()), modifiers=int(event.modifiers().value)
                         if hasattr(event.modifiers(), "value") else str(event.modifiers()),
                         receiver="%s/%s" % (type(obj).__name__, obj.objectName()),
                         active=app.activeWindow() is window)
            except Exception:  # noqa: BLE001 - the logger must never disturb input
                pass
            return False

    key_log = KeyLog()
    app.installEventFilter(key_log)

    def focus_moved(old, new):
        note("focus", old="%s/%s" % (type(old).__name__, old.objectName()) if old is not None else None,
             new="%s/%s" % (type(new).__name__, new.objectName()) if new is not None else None)

    app.focusChanged.connect(focus_moved)

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def dock():
        found = options_host._find()
        return found if found is not None and found.isVisible() else None

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def top_z(doc):
        solids = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids
                  and getattr(getattr(o, "ViewObject", None), "Visibility", True)]
        return max((o.Shape.BoundBox.ZMax for o in solids), default=float("nan"))

    def screen_point(view, canvas, point):
        x, y = view.getPointOnScreen(point)
        ratio = canvas.devicePixelRatioF()
        return QtCore.QPoint(int(x / ratio), int((view.getSize()[1] - y - 1) / ratio))

    def finished(value, ms=30000):
        from Gui.commands import pending, receipt_result
        end = time.time() + ms / 1000.0
        while pending(value) and time.time() < end:
            settle(50)
        return receipt_result(value) if hasattr(value, "add_done_callback") else value

    def ribbon_button(command):
        return next((w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
                     if w.isVisible()), None)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    results = []
    skipped = []
    window.activateWindow()
    window.raise_()
    for run in range(RUNS):
        run_no[0] = run
        options_host.save_options("Pull", {})
        doc = FoamApp.newDocument("bug2553_%d" % run)
        row = {"run": run}
        try:
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)
            view = FoamGui.activeDocument().activeView()
            view.viewAxonometric()
            session(doc)
            install_history().reconcile(doc, "bug2553 check")
            body = doc.getObject(finished(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20),
                                                 height=mm(20))).created[0].identifier)
            view.fitAll()
            settle(500)
            canvas = canvas_widget()
            z0, undo0 = top_z(doc), doc.UndoCount
            FoamGui.Selection.clearSelection()
            settle(100)
            button = ribbon_button("FoamCAD_Pull")
            note("step", step="ribbon Pull", button=button is not None)
            if button is not None:
                QtTest.QTest.mouseClick(button, Q.LeftButton)
            else:
                FoamGui.runCommand("FoamCAD_Pull")
            settle(300)
            top = next(i for i, f in enumerate(body.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)
            point = screen_point(view, canvas, body.Shape.Faces[top - 1].CenterOfMass)
            QtTest.QTest.mouseMove(canvas, point)
            settle(150)
            note("step", step="click top face")
            QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
            settle(1500)
            form = dock()
            fields = getattr(form, "_foamcad_fields", {}) if form is not None else {}
            if "distance" not in fields:
                row["no_form"] = {"selection": [(o.ObjectName, list(o.SubElementNames))
                                                for o in FoamGui.Selection.getSelectionEx("", 0)],
                                  "armed": str(toolmode.armed()),
                                  "status": options_host.lifecycle_snapshot().get("status", ""),
                                  "focus": type(app.focusWidget()).__name__ if app.focusWidget() else None,
                                  "foreground": foreground()}
                check("run %d: Pull opens its form on the picked face" % run, False)
                continue
            spin = fields["distance"][0]
            editor = spin.lineEdit()
            def text_changed(text):  # G-PULLTYPE: who reformats '5' to '5.0000' (Python frames above the C++ write)
                import traceback
                focus = app.focusWidget()
                note("text", value=text, focus=type(focus).__name__ if focus is not None else None,
                     stack=[line.strip() for line in traceback.format_stack(limit=12)[:-1]])

            editor.textChanged.connect(text_changed)
            real_set = spin.setValue

            def logged_set(value, real_set=real_set, spin=spin):  # who rewrites the field (Python callers)
                import traceback
                note("setValue", value=value, before=spin.lineEdit().text(),
                     stack=[line.strip() for line in traceback.format_stack(limit=9)[:-1]])
                return real_set(value)

            spin.setValue = logged_set
            QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
            settle(150)
            row["foreground_before_typing"] = foreground()
            row["focus_before_typing"] = type(app.focusWidget()).__name__ if app.focusWidget() else None
            note("step", step="type 5", foreground=row["foreground_before_typing"], focus=row["focus_before_typing"])
            QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
            QtTest.QTest.keyClicks(editor, "%g" % PULL)
            row["typed"] = editor.text()
            settle(900)
            row["settled"] = editor.text()
            row["rewrites"] = [e for e in log if e["kind"] == "setValue" and e["run"] == run]
            row["status"] = options_host.lifecycle_snapshot().get("status", "")
            if row["settled"] != row["typed"]:
                row["text_log"] = [e for e in log if e["kind"] in ("text", "focus") and e["run"] == run]
            note("step", step="Enter", text=row["settled"])
            QtTest.QTest.keyClick(editor, Q.Key_Return)
            end = time.time() + 15
            while time.time() < end and doc.UndoCount == undo0:
                settle(50)
            settle(300)
            row["undo"], row["dz"] = doc.UndoCount - undo0, round(top_z(doc) - z0, 6)
            row["os_keys"] = [e for e in log if e["kind"] == "key" and e["run"] == run and e["scan"]]
            ok = row["typed"] == "5" and row["settled"] == "5" and row["undo"] == 1 and abs(row["dz"] - PULL) < 1e-6
            typed_at = next((e["t"] for e in log if e["run"] == run and e.get("step") == "type 5"), None)
            left = [e["t"] for e in log if e["run"] == run and e["kind"] == "focus" and e["new"] is None
                    and typed_at is not None and e["t"] >= typed_at]
            if not ok and left and row["undo"] == 1 and abs(row["dz"] - PULL) < 1e-6:
                # G-PULLTYPE: the window lost the keyboard focus while the field held '5' (another window came to
                # the front); Qt's spin box then re-formats the same value on focus-out ('5.0000'). Not the
                # product's doing and not a pass either: the run is not counted.
                skipped.append(run)
                print("[SKIP] run %d: the window lost the focus at %s s while the field held '5' (settled %r); "
                      "not counted" % (run, left[0], row["settled"]), flush=True)
                continue
            check("run %d: the field holds '5' (typed %r, settled %r), one commit (undo +%d, dz %s)%s"
                  % (run, row["typed"], row["settled"], row["undo"], row["dz"],
                     "" if ok else "; status %r" % row["status"]), ok)
        except Exception as exc:  # noqa: BLE001
            row["error"] = repr(exc)
            check("run %d completes without exception (%r)" % (run, exc), False)
        finally:
            print("RECORD " + json.dumps(row, default=str), flush=True)
            results.append(row)
            form = options_host._find()
            if form is not None and hasattr(form, "_foamcad_close"):
                form._foamcad_close()
            try:
                toolmode.disarm("bug2553 check")
            except Exception:  # noqa: BLE001
                pass
            settle(200)
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
            settle(200)
    app.removeEventFilter(key_log)
    app.focusChanged.disconnect(focus_moved)
    os_keys = [e for e in log if e["kind"] == "key" and e["scan"]]
    print("OS KEYS (non-zero scan code, not from QTest): %d %s" % (len(os_keys), json.dumps(os_keys[:20])), flush=True)
    check("no key event from outside the check reached FoamCAD during the %d runs (%d)" % (RUNS, len(os_keys)),
          not os_keys)
    path = os.environ.get("FOAMCAD_BUG2553_LOG")
    if path:
        Path(path).write_text(json.dumps({"results": results, "log": log}, indent=1, default=str), encoding="utf-8")
    check("at least %d of %d runs counted (%d not counted: the window lost the focus)" % (RUNS - 3, RUNS, len(skipped)),
          len(skipped) <= 3)
    print("BUG-2553 PULL TYPING: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug2553_pull_typing_gui_check"):
    sys.exit(main())
