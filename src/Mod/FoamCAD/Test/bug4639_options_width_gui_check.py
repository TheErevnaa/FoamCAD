# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4639, no Options panel scrolls sideways at a narrow dock width.

    python Distribution/gui_evidence.py --script Test/bug4639_options_width_gui_check.py --timeout 900

Every FoamCAD ribbon action (`ribbon_spec.iter_buttons`) is clicked on a 20 mm box with a face, the body, an edge
or nothing selected (the first that opens the Options panel), plus the Dynamic Grid panel. The panel is made
`FOAMCAD_WIDTH_PX` wide (default 300) and must not need a sideways scroll bar; a FAIL names the widgets wider than
the panel's viewport, and each panel's check-box rows must hold their own label (one line, not a label line over a
bare box). Dialogs a tool opens are cancelled. `FOAMCAD_WIDTH_ONLY` takes a comma list of action substrings.
"""
import os
import sys
import time
import traceback
from pathlib import Path

import ctypes

# Not imported from gui_block_by_tool_check: that check runs itself when imported under its own name.
SKIP = ("FoamCAD_CheckForUpdates", "FoamCAD_StartAgentSession")
#: Panels whose Options panel is saved as a picture (P24_CHECK_EVIDENCE/bug4639).
SHOTS = ("DynamicGrid", "VolumeExtract", "Wrap")


def native_dialogs():
    """The visible native dialogs (class #32770: a Windows file dialog, a message box) of this process."""
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    pid = os.getpid()
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def each(hwnd, _lparam):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(ctypes.c_void_p(hwnd), name, 64)
            if name.value == "#32770":
                found.append(hwnd)
        return True

    user32.EnumWindows(proto(each), None)
    return found


def close_native(hwnd):
    """WM_CLOSE to a native dialog: its Cancel."""
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, None, None)

#: actions that open files, the network or another mode rather than an Options panel
NOT_PANELS = ("Export", "Import", "Open", "Save", "Print", "Update", "Agent", "Quit", "Close", "Recent", "Publish",
              "Screenshot", "Package", "Tutorial", "Help", "About", "Preferences", "Mode", "Photo", "Image",
              "Insert", "Load", "Workflow", "Library", "Delete", "Cut")


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.ribbon_spec import iter_buttons

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    width = int(os.environ.get("FOAMCAD_WIDTH_PX") or 300)
    only = [p for p in (os.environ.get("FOAMCAD_WIDTH_ONLY") or "").split(",") if p]
    passed = failed = 0
    opened = []

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def answer():
        popup = app.activePopupWidget()
        if popup is not None:
            popup.close()
        modal = app.activeModalWidget()
        if modal is not None:
            modal.reject()
        native = native_dialogs()
        for hwnd in native:
            if hwnd in seen:  # closed one tick after it was first seen, as gui_block_by_tool_check does (BUG-2640)
                close_native(hwnd)
        seen.clear()
        seen.update(native)

    seen = set()
    ticker = QtCore.QTimer()
    ticker.setInterval(200)
    ticker.timeout.connect(answer)
    ticker.start()

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def close_options():
        dock = options()
        if dock is not None:
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                dock.close()
        try:
            FoamGui.Control.closeDialog()
        except Exception:  # noqa: BLE001
            pass
        settle(0.2)

    state = {"doc": None}

    def fixture():
        doc = state["doc"]
        if doc is not None and doc.Name in FoamApp.listDocuments() and len(doc.Objects) == 1:
            return doc
        if doc is not None and doc.Name in FoamApp.listDocuments():
            FoamApp.closeDocument(doc.Name)
        doc = FoamApp.newDocument("WidthAudit")
        body = doc.addObject("Part::Feature", "Box")
        body.Shape = Part.makeBox(20, 20, 20)
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        state["doc"] = doc
        return doc

    def measure(name):
        dock = options()
        if window.dockWidgetArea(dock) != QtCore.Qt.NoDockWidgetArea and not dock.isFloating():
            window.resizeDocks([dock], [width], QtCore.Qt.Horizontal)
        else:
            dock.resize(width, dock.height())
        settle(0.3)
        scroll = dock.findChild(QtWidgets.QScrollArea)
        if scroll is None:
            return
        view = scroll.viewport().width()
        body = scroll.widget()
        bar = scroll.horizontalScrollBar().maximum()
        too_wide = [w for w in body.findChildren(QtWidgets.QWidget)
                    if w.isVisible() and max(w.minimumSizeHint().width(), w.minimumWidth()) > view]
        # the deepest ones first: a too-wide widget none of whose children is too wide is the cause
        causes = [w for w in too_wide if not any(c in too_wide for c in w.findChildren(QtWidgets.QWidget))]
        wide = ["%s %s in %s (%d px)" % (type(w).__name__, w.objectName() or getattr(w, "text", lambda: "")()[:30],
                                         w.parentWidget().objectName() if w.parentWidget() else "",
                                         max(w.minimumSizeHint().width(), w.minimumWidth()))
                for w in causes + [w for w in too_wide if w not in causes]]
        check("%s: the Options panel fits %d px (viewport %d px, sideways scroll %d)%s"
              % (name, dock.width(), view, bar, "; wider: " + ", ".join(wide[:6]) if bar > 0 else ""), bar == 0)
        form_labels = [w for w in body.findChildren(QtWidgets.QCheckBox) if w.isVisible() and not w.text()]
        check("%s: every check box holds its label (%d bare)" % (name, len(form_labels)), not form_labels)
        if any(key in name for key in SHOTS):  # the three panels the 2026-12-08 sweep fixed, for the owner's look
            folder = Path(os.environ.get("P24_CHECK_EVIDENCE") or os.environ.get("TEMP") or ".") / "bug4639"
            folder.mkdir(parents=True, exist_ok=True)
            dock.grab().save(str(folder / ("%s.png" % name)))
        opened.append(name)

    actions = {}
    for _tab, _group, button in iter_buttons():
        action = button.action
        if (action.startswith("FoamCAD_") and action not in SKIP and not any(w in action for w in NOT_PANELS)
                and (not only or any(p in action for p in only))):
            actions.setdefault(action, button.label)
    print("BUG-4639 width audit: %d actions at %d px" % (len(actions), width), flush=True)
    try:
        for action in actions:
            try:
                close_options()
                doc = fixture()
                body = doc.getObject("Box")
                for sub in ("Face6", "", "Edge1", None):
                    FoamGui.Selection.clearSelection()
                    if sub is not None:
                        FoamGui.Selection.addSelection(doc.Name, body.Name, sub)
                    command = FoamGui.Command.get(action)
                    if command is None or not command.isActive():
                        continue
                    FoamGui.runCommand(action, 0)
                    settle(0.6)
                    if options() is not None:
                        measure(action)
                        break
                    close_options()
            except Exception:  # noqa: BLE001 - one tool's failure does not end the audit
                check("%s: opened without an exception\n%s" % (action, traceback.format_exc()), False)
        close_options()
        if not only or any("Grid" in p for p in only):
            fixture()
            FoamGui.runCommand("FoamCAD_DynamicGrid", 0)
            settle(1.0)
            if options() is not None:
                measure("FoamCAD_DynamicGrid")
            close_options()
    finally:
        ticker.stop()
    print("panels measured: %d" % len(opened), flush=True)
    check("at least 20 Options panels were measured (%d)" % len(opened), len(opened) >= 20 or only)
    print("BUG-4639 options width: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug4639_options_width_gui_check"):
    sys.exit(main())
