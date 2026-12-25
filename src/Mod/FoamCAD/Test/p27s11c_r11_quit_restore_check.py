# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 11 (live GUI): BUG-4439, BUG-4440, BUG-4441 and BUG-4442.

BUG-4439 (R26 c1): a console line ``import App`` rebinds the name App in __main__ to a namespace package. The core's
setActiveDocument then ran ``App.setActiveDocument(..)`` / ``Gui.ActiveDocument=..`` by those names, failed, and left
FoamGui.ActiveDocument holding a closed document's deleted wrapper; the ribbon's 350 ms tick read its ActiveView and
raised ReferenceError during app_quit. The check rebinds App the same way, closes documents, and reads what the tick
reads; it also checks the tick stops when the main window emits mainWindowClosed().

BUG-4440 (R26): Restore Selected's file dialog opened in build/release/bin (the process's working directory: no
remembered folder, a bare suggested name) and the GUI thread hung listing it. The check presses Restore Selected on a
recovery dialog with one unsaved-document record and reads the Qt file dialog's folder.

BUG-4441 (R26, low confidence): a document labelled "Python console" got a checkpoint. The R26 harness's find() typed
"Python console" into Find command and pressed Return; the check reads what that search runs and that console input
leaves the document list alone.

BUG-4442 (R26): the console's call-tip list never showed in the harness's screenshots, which were view_capture
target=view (the scene render alone). The check types "App." into the console and takes ui_state's screenshot and
view_capture target=window (the list must be in both, pixel-compared with the list's own grab) and target=view (the
reply must name the list in popups_left_out). Images go to R11_SHOTS (default: the temp folder).

Run with ``Distribution/gui_evidence.py --script Test/p27s11c_r11_quit_restore_check.py`` (isolated profile).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import time
import types


#: BUG-4444: the longest wait for the console's call-tip list to show with items.
TIPS_TIMEOUT = 10.0
FAILED = []


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""), flush=True)
    if not ok:
        FAILED.append(label)
    return ok


def pump(seconds):
    from PySide6 import QtWidgets
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)


def pump_until(predicate, seconds):
    """Process events until *predicate* holds or *seconds* pass; the predicate's last value."""
    from PySide6 import QtWidgets
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def report_text():
    import FoamGui
    from PySide6 import QtWidgets
    texts = [w.toPlainText() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QTextEdit)
             if w.metaObject().className() == "Gui::DockWnd::ReportOutput"]
    return "\n".join(texts)


def bug_4439():
    import __main__
    import FoamApp
    import FoamGui
    from PySide6 import QtCore
    from Gui import commands_views, ribbon

    seen = []
    previous_hook = sys.unraisablehook
    sys.unraisablehook = lambda u: seen.append("%s: %s" % (type(u.exc_value).__name__, u.exc_value))
    before = report_text().count("has no attribute 'setActiveDocument'")
    saved_app = __main__.App
    try:
        exec("import App", __main__.__dict__)  # what R26 c1 typed into the console
        check("the console name App is rebound away from FoamApp (the R26 c1 state)", __main__.App is not FoamApp,
              repr(__main__.App))
        try:
            exec('App.setActiveDocument("")\nApp.ActiveDocument=None', __main__.__dict__)
            old_script = "ran"
        except AttributeError as exc:
            old_script = "AttributeError: %s" % exc
        check("the script the core used to run now fails (the red condition)", old_script.startswith("AttributeError"),
              old_script)

        first = FoamApp.newDocument("R11QuitA")
        second = FoamApp.newDocument("R11QuitB")
        pump(0.5)
        check("the second document is active", FoamGui.ActiveDocument is not None
              and FoamGui.ActiveDocument.Document.Name == second.Name)
        FoamApp.closeDocument(second.Name)
        pump(0.5)
        try:
            name = FoamGui.ActiveDocument.Document.Name if FoamGui.ActiveDocument is not None else None
        except ReferenceError as exc:
            name = "ReferenceError: %s" % exc
        check("closing the active document leaves the other one active, not a deleted wrapper", name == first.Name,
              name)
        FoamApp.closeDocument(first.Name)
        pump(0.5)
        check("closing the last document leaves FoamGui.ActiveDocument None", FoamGui.ActiveDocument is None,
              repr(FoamGui.ActiveDocument))
        check("FoamApp.ActiveDocument is None too", FoamApp.ActiveDocument is None, repr(FoamApp.ActiveDocument))
        errors = []
        try:
            commands_views.active_view()
            tabs = getattr(ribbon._SHELL[0], "_foamcad_tabs", None)
            if tabs is not None:
                ribbon._sync_active_tab(tabs)
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (type(exc).__name__, exc))
        check("the ribbon tick's reads raise nothing after the close", not errors, errors)
        check("no 'has no attribute setActiveDocument' warning in the report view",
              report_text().count("has no attribute 'setActiveDocument'") == before)
        check("no unraisable ReferenceError", not [s for s in seen if "ReferenceError" in s], seen)
    finally:
        __main__.App = saved_app
        sys.unraisablehook = previous_hook

    dock = ribbon._SHELL[0]
    timer = getattr(dock, "_foamcad_sync", None)
    if not check("the ribbon sync timer exists and runs", timer is not None and timer.isActive()):
        return
    window = FoamGui.getMainWindow()
    invoked = QtCore.QMetaObject.invokeMethod(window, "mainWindowClosed", QtCore.Qt.ConnectionType.DirectConnection)
    pump(0.2)
    stopped = not timer.isActive()
    timer.start()  # this session goes on
    check("mainWindowClosed() stops the ribbon sync tick", stopped, "invoked=%s" % invoked)


def bug_4440():
    import FoamApp
    from PySide6 import QtCore, QtWidgets
    from Gui import options_host, recovery_dialog

    diagnostics = os.path.join(FoamApp.getUserAppDataDir(), "Diagnostics")

    def hangs():
        try:
            return {n for n in os.listdir(diagnostics) if n.startswith("hang-")}
        except OSError:
            return set()
    hangs_before = hangs()
    remembered = options_host.dialog_folder("document")
    print("  cwd=%s  remembered document folder=%r  default=%r" % (
        os.getcwd(), remembered, options_host.default_dialog_folder()), flush=True)
    check("no remembered document folder (the R26 state)", remembered == "", remembered)

    record = types.SimpleNamespace(document="R11Restore", created_ns=time.time_ns(), source_path="", reason="timer",
                                   size=2048, owner="", file="1700000000000000000.foamcad")
    catalog = types.SimpleNamespace(records=[record], errors=[])
    dialog = recovery_dialog._dialog_class()(types.SimpleNamespace(), catalog, None)
    dialog.show()
    pump(0.3)
    seen = {}

    def answer():
        found = [w for w in _qt_live.top_level_widgets()
                 if isinstance(w, QtWidgets.QFileDialog) and w.isVisible()]
        if not found:
            QtCore.QTimer.singleShot(100, answer)
            return
        file_dialog = found[0]
        seen["name"] = file_dialog.objectName()
        seen["folder"] = file_dialog.directory().absolutePath()
        edit = file_dialog.findChild(QtWidgets.QLineEdit, "fileNameEdit")
        seen["file"] = edit.text() if edit is not None else None
        pump(3.0)  # long enough for a stall to be noticed
        file_dialog.reject()

    os.environ["FOAMCAD_MCP_INPUT"] = "1"  # the Qt dialog (as under the MCP input tools), which this check can read
    try:
        QtCore.QTimer.singleShot(100, answer)
        dialog.restore_button.click()
    finally:
        os.environ.pop("FOAMCAD_MCP_INPUT", None)
        dialog.close()
        dialog.deleteLater()
    folder = os.path.normcase(os.path.normpath(seen.get("folder", "")))
    cwd = os.path.normcase(os.path.normpath(os.getcwd()))
    print("  file dialog: %s" % seen, flush=True)
    check("Restore Selected opened the file dialog", bool(seen), seen)
    check("BUG-4440: it does not open in the working directory", folder != cwd, "%s vs cwd %s" % (folder, cwd))
    check("BUG-4440: nor in a bin folder", os.path.basename(folder) != "bin", folder)
    check("BUG-4440: it opens in the default folder (last-used, Documents or home)",
          folder == os.path.normcase(os.path.normpath(options_host.default_dialog_folder())), folder)
    check("the suggested file name is the record's", (seen.get("file") or "").startswith("R11Restore-recovered-"),
          seen.get("file"))
    pump(2.0)
    check("no hang dump was written", hangs() == hangs_before, sorted(hangs() - hangs_before))


def bug_4441():
    import FoamApp
    from Gui import command_search

    top = command_search.rank("Python console", command_search.described_catalog(),
                              command_search.recent_actions())[:3]
    print("  Find command 'Python console' ranks: %s" % [(e.label, e.action) for e in top], flush=True)
    check("BUG-4441: Find command's first match for 'Python console' is the Python console panel",
          bool(top) and "python console" in top[0].label.casefold(), top and (top[0].label, top[0].action))
    check("BUG-4441: no document-creating command among its first three matches",
          not [e.action for e in top if e.action in ("Std_New", "FoamCAD_NewProject", "Std_Open")])
    return set(FoamApp.listDocuments())


def matches(path, widget, window):
    """Whether *widget* appears in the PNG at *path* (a grab of *window*) where it sits: a 12x12 sample grid compared
    with the widget's own grab, mean channel difference under 24."""
    from PySide6 import QtCore, QtGui
    image = QtGui.QImage(path)
    ratio = image.width() / window.width()
    at = widget.mapTo(window, QtCore.QPoint(0, 0))
    own = widget.grab().toImage().scaled(round(widget.width() * ratio), round(widget.height() * ratio))
    total = count = 0
    for i in range(12):
        for j in range(12):
            x, y = int((i + 0.5) * own.width() / 12), int((j + 0.5) * own.height() / 12)
            a, b = QtGui.QColor(own.pixel(x, y)), QtGui.QColor(image.pixel(round(at.x() * ratio) + x,
                                                                            round(at.y() * ratio) + y))
            total += abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue())
            count += 3
    return total / count < 24, round(total / count, 1)


def bug_4442(documents_before):
    import tempfile
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui import agent_session, input_tools

    shots = os.environ.get("R11_SHOTS") or tempfile.gettempdir()
    os.makedirs(shots, exist_ok=True)
    doc = FoamApp.newDocument("R11Tips")
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    FoamGui.SendMsgToActiveView("ViewFit")
    pump(1.0)
    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, "Python console")
    if dock is not None:
        dock.show()
        dock.raise_()
    console = next((w for w in window.findChildren(QtWidgets.QPlainTextEdit)
                    if w.metaObject().className() == "Gui::PythonConsole"), None)
    if not check("the Python console is shown", console is not None and console.isVisible()):
        return
    console.setFocus()
    pump(0.3)
    QtTest.QTest.keyClicks(console, "App.")

    def tips_list():
        return next((w for w in console.findChildren(QtWidgets.QListWidget)
                     if w.metaObject().className() == "Gui::CallTipsList"), None)
    # BUG-4444: wait on the popup's state (shown, with items), not a fixed time; it lags on a loaded machine.
    waited = time.time()
    pump_until(lambda: tips_list() is not None and tips_list().isVisible() and tips_list().count() > 0, TIPS_TIMEOUT)
    tips = tips_list()
    print("  call-tip list state reached after %.2f s (timeout %.0f s)" % (time.time() - waited, TIPS_TIMEOUT),
          flush=True)
    if not check("typing 'App.' opens the call-tip list", tips is not None and tips.isVisible() and tips.count() > 0,
                 tips is not None and tips.count()):
        return
    print("  call tips: %d items at %s" % (tips.count(), tips.geometry().getRect()), flush=True)

    path = os.path.join(shots, "r11-tips-ui_state.png")
    input_tools._screenshot(doc, path, None)
    shown = tips.isVisible()
    found = matches(path, tips, window) if shown else (False, None)
    check("BUG-4442: ui_state's screenshot shows the call-tip list (%s)" % path, shown and found[0],
          "visible after=%s, difference=%s" % (shown, found[1]))

    path = os.path.join(shots, "r11-tips-view_capture-window.png")
    reply = agent_session.capture_view(doc, {"path": path, "target": "window"})
    shown = tips.isVisible()
    found = matches(path, tips, window) if shown else (False, None)
    check("BUG-4442: view_capture target=window shows the call-tip list (%s)" % path, shown and found[0],
          "visible after=%s, difference=%s, left out=%s" % (shown, found[1], reply.get("popups_left_out")))

    path = os.path.join(shots, "r11-tips-view_capture-view.png")
    reply = agent_session.capture_view(doc, {"path": path, "view": "current", "fit": False})
    print("  target=view: popups_left_out=%s note=%r" % (reply.get("popups_left_out"), reply.get("popups_note")),
          flush=True)
    check("BUG-4442: view_capture target=view says the visible call-tip list is not in its image",
          "Gui::CallTipsList" in (reply.get("popups_left_out") or []) and bool(reply.get("popups_note")),
          reply.get("popups_left_out"))
    QtTest.QTest.keyClick(console, QtCore.Qt.Key.Key_Escape)
    for _ in range(4):
        QtTest.QTest.keyClick(console, QtCore.Qt.Key.Key_Backspace)
    pump(0.3)
    check("BUG-4441: console input created no document",
          set(FoamApp.listDocuments()) - documents_before == {doc.Name},
          sorted(set(FoamApp.listDocuments()) - documents_before))
    FoamApp.closeDocument(doc.Name)


def main():
    bug_4439()
    bug_4440()
    bug_4442(bug_4441())
    return 1 if FAILED else 0  # BUG-4445: the exit code matches the [FAIL] markers


sys.exit(main())
