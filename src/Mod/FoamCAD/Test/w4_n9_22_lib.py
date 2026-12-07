# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-22: shared drivers for the mechanical-part journey scripts (Test/w4_n9_22_*_gui_check.py).

Imported by the journey scripts that run inside Distribution/gui_evidence.py. Nothing here edits product code.

Input route used by the drivers (stated again in every step record):
  * ribbon button            = real mouse click on the QToolButton (QTest.mouseClick)
  * numbers in a panel field = double-click, Ctrl+A, typed digits, Tab
  * choice in a combo        = keyboard on the focused combo
  * Done / Create buttons    = real mouse click
  * the SELECTION (faces, sketches) is made through Gui.Selection.addSelection (API selection with a picked
    point), not by canvas picking; the file chooser of Import DXF is not driven (the panel opens on a path).
  * read-back after each model-changing step: FoamCAD document objects/shapes (the in-process equivalent of
    document_inspect/query); the foamcad MCP server was not connectable in this session, so no MCP read-back
    is claimed.
"""
import json
import math
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from Gui import panel as panel_module  # noqa: E402,F401
from Gui.commands import invoke as _invoke, session  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from job_wait import jobs_idle  # noqa: E402
from job_wait import resolve as _resolve  # noqa: E402


def invoke(operation_id, **params):
    """BUG-3037: a routed command's final result. Since PLAN-019/021 execution is scheduled and invoke returns a
    pending Receipt; the journeys read the result straight away (``.created`` of a queued CAD.SKETCH.CONSTRAIN)."""
    return _resolve(_invoke(operation_id, **params))

OUT = Path(os.environ.get("FOAMCAD_W4_N9_22_OUT") or os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n9_22_lib"))
OUT.mkdir(parents=True, exist_ok=True)
Q = QtCore.Qt
window = FoamGui.getMainWindow()
app = QtWidgets.QApplication.instance()

passed = 0
failed = 0
steps = []
defects = []


def mm(v):
    return Quantity(float(v), "mm")


def info(text):
    print("[INFO] " + text, flush=True)


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)
    return bool(condition)


def pump(n=10):
    for _ in range(n):
        app.processEvents()


def wait(ms=200):
    QtTest.QTest.qWait(ms)
    wait_for(jobs_idle, 300.0)  # PLAN-019 P3: a scheduled command finishes on a pool worker
    pump(3)


def wait_for(cond, timeout=6.0, step=50):
    waited = 0.0
    while waited < timeout:
        try:
            if cond():
                return True
        except RuntimeError:
            pass
        QtTest.QTest.qWait(step)
        waited += step / 1000.0
    return False


def close(a, b, rel=1e-5, absolute=1e-6):
    return abs(a - b) <= max(absolute, rel * max(1.0, abs(b)))


class Invalid(Exception):
    """The panel could not be driven the way a user would; the step is invalid, not passed."""


class Fallback(Exception):
    """The step already recorded its failure; the caller continues from a facade fallback."""


# ------------------------------------------------------------------ step records


def record(step, route, oracle, ok, evidence, note=""):
    """One journey row. ``ok`` is True / False / None (None = not done)."""
    result = "not done" if ok is None else ("pass" if ok else "fail")
    steps.append(dict(step=step, route=route, oracle=oracle, result=result, evidence=evidence, note=note))
    check("%s [%s] oracle: %s" % (step, route, oracle), bool(ok), evidence)
    return bool(ok)


def defect(key, summary, repro):
    """A defect candidate; the lead numbers it. ``key`` is a local label (D1..)."""
    defects.append(dict(key=key, summary=summary, repro=repro))
    info("DEFECT-CANDIDATE %s: %s" % (key, summary))


def dump(name):
    OUT.mkdir(parents=True, exist_ok=True)  # W7-X35: a check that sets its own L.OUT (w4_h6_perf, ...) never created it
    path = OUT / ("%s.steps.json" % name)
    path.write_text(json.dumps(dict(passed=passed, failed=failed, steps=steps, defects=defects), indent=1),
                    encoding="utf-8")
    info("steps written to %s" % path)


# ------------------------------------------------------------------ real-input drivers


def options_dock():
    return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")


def status_text():
    dock = options_dock()
    label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock is not None else None
    return label.text() if label is not None else ""


def ribbon_button(action):
    name = "FoamCADRibbon_" + action

    def find():
        for w in window.findChildren(QtWidgets.QToolButton, name):
            if w.isVisible() and w.isEnabled():
                return w
        return None

    button = find()
    if button is None:
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            bar = tabs.tabBar()
            for i in range(tabs.count()):
                QtTest.QTest.mouseClick(bar, Q.LeftButton, Q.NoModifier, bar.tabRect(i).center())
                wait(150)
                button = find()
                if button is not None:
                    break
    if button is None:
        seen = [(w.isVisible(), w.isEnabled()) for w in window.findChildren(QtWidgets.QToolButton, name)]
        raise Invalid("ribbon button %s is not visible and enabled (buttons found: visible/enabled %s)"
                      % (action, seen))
    return button


def click_ribbon(action):
    button = ribbon_button(action)
    if button.popupMode() == QtWidgets.QToolButton.MenuButtonPopup:
        wait(300)  # responsive ribbon may settle after changing tabs
        option = QtWidgets.QStyleOptionToolButton()
        button.initStyleOption(option)
        area = button.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, option,
                                             QtWidgets.QStyle.SC_ToolButton, button)
        # A compact split button can be 27 px wide: its centre is the arrow,
        # even when the stylesheet reports the full button as the main rect.
        point = QtCore.QPoint(area.left() + min(5, max(1, area.width() // 4)), area.center().y())
        QtTest.QTest.mouseClick(button, Q.LeftButton, Q.NoModifier, point)
    else:
        QtTest.QTest.mouseClick(button, Q.LeftButton)
    wait(300)


def open_tool(action):
    click_ribbon(action)
    if not wait_for(lambda: options_dock() is not None and options_dock().isVisible(), 5.0):
        raise Invalid("%s did not open the Options card" % action)
    dock = options_dock()
    for group in (getattr(dock, "_foamcad_groups", {}) or {}).values():
        try:
            toggle = group[0] if isinstance(group, tuple) else group
            if hasattr(toggle, "isChecked") and not toggle.isChecked():
                QtTest.QTest.mouseClick(toggle, Q.LeftButton, Q.NoModifier, toggle.rect().center())
        except Exception:  # noqa: BLE001
            pass
    pump(5)
    for name, default in (("reversed", False), ("symmetric", False), ("merge", True), ("swap", False)):
        pair = dock._foamcad_fields.get(name)
        if pair is not None and isinstance(pair[0], QtWidgets.QCheckBox):
            pair[0].setChecked(default)
    for name, default in (("operation", None), ("end_condition", "Dimension"), ("result_policy", "Modify")):
        pair = dock._foamcad_fields.get(name)
        if pair is not None and isinstance(pair[0], QtWidgets.QComboBox):
            box = pair[0]
            box.setCurrentIndex(0 if default is None else max(0, box.findText(default)))
    pump(5)
    return dock


def field(dock, name):
    pair = dock._foamcad_fields.get(name)
    if pair is None:
        raise Invalid("panel has no field %s (has %s)" % (name, sorted(dock._foamcad_fields)))
    widget = pair[0]
    if not widget.isVisibleTo(dock.widget()) or not widget.isEnabled():
        raise Invalid("field %s is not visible/enabled" % name)
    return widget


def type_number(widget, value):
    edit = widget.lineEdit()
    QtTest.QTest.mouseDClick(edit, Q.LeftButton, Q.NoModifier, edit.rect().center())
    QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
    QtTest.QTest.keyClicks(edit, ("%g" % value) if not isinstance(value, str) else value)
    QtTest.QTest.keyClick(edit, Q.Key_Tab)
    pump(8)
    if not close(widget.value(), float(value), 1e-6, 1e-6):
        raise Invalid("typed %r but the field holds %r" % (value, widget.value()))


def type_text(widget, text):
    QtTest.QTest.mouseDClick(widget, Q.LeftButton, Q.NoModifier, widget.rect().center())
    QtTest.QTest.keyClick(widget, Q.Key_A, Q.ControlModifier)
    QtTest.QTest.keyClicks(widget, text)
    QtTest.QTest.keyClick(widget, Q.Key_Tab)
    pump(8)


def pick_combo(widget, text):
    items = [widget.itemText(i) for i in range(widget.count())]
    if text not in items:
        raise Invalid("combo has no item %r (has %s)" % (text, items))
    widget.setFocus(Q.TabFocusReason)
    pump(5)
    want = items.index(text)
    for _ in range(len(items) + 2):
        if widget.currentIndex() == want:
            break
        QtTest.QTest.keyClick(widget, Q.Key_Down if want > widget.currentIndex() else Q.Key_Up)
        pump(5)
    if widget.currentText() != text:
        raise Invalid("combo stayed on %r, wanted %r" % (widget.currentText(), text))


def tick(widget, state):
    if widget.isChecked() != state:
        QtTest.QTest.mouseClick(widget, Q.LeftButton, Q.NoModifier, QtCore.QPoint(8, widget.height() // 2))
        pump(5)
    if widget.isChecked() != state:
        raise Invalid("check box did not take the click (%s)" % type(widget).__name__)


def trigger_action(command):
    """Trigger a ribbon drop-down entry (a QAction, not a tool button); returns the route text."""
    actions = [a for a in window.findChildren(QtGui.QAction) if a.objectName().endswith(command)]
    enabled = [a for a in actions if a.isEnabled()]
    if enabled:
        enabled[0].trigger()
        pump(10)
        return "menu action trigger"
    FoamGui.runCommand(command, 0)
    pump(10)
    return "Gui.runCommand (menu action %s)" % ("disabled" if actions else "not found")


def click_done(dock):
    QtTest.QTest.mouseClick(dock._foamcad_apply_button, Q.LeftButton)
    wait(300)


def commit(doc):
    """Click Done (real mouse click); return how many undo steps the commit added."""
    dock = options_dock()
    if dock is None:
        raise Invalid("the Options card closed before Done")
    before = doc.UndoCount
    click_done(dock)
    wait_for(lambda: doc.UndoCount != before, 8.0)
    wait_for(lambda: not any("Touched" in o.State for o in doc.Objects), 5.0)
    wait(200)
    return doc.UndoCount - before


def close_tool():
    dock = options_dock()
    if dock is not None:
        try:
            dock._foamcad_close()
        except Exception:  # noqa: BLE001
            pass
    pump(10)
    FoamGui.Selection.clearSelection()


# ------------------------------------------------------------------ document helpers


def new_doc(name):
    close_tool()
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.activeDocument().activeView().viewAxonometric()
    from Gui.history_observer import install as install_history
    session(doc)
    install_history().reconcile(doc, "fixture " + name)
    return doc


def select(doc, *items):
    """items: "Name", "Name.FaceN", or ("Name", "FaceN", (x, y, z)) with a picked point."""
    FoamGui.Selection.clearSelection()
    for item in items:
        if isinstance(item, tuple):
            name, sub, point = item
            FoamGui.Selection.addSelection(doc.Name, name, sub, *point)
        else:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
    pump(10)


def bodies(doc):
    return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]


def tip_shape(doc):
    """Shape of the last Body (its Tip)."""
    found = bodies(doc)
    return found[-1].Shape if found else None


def undo_steps(doc):
    return doc.UndoCount


def face_at_z(shape, z, largest=True):
    best = None
    for i, f in enumerate(shape.Faces, 1):
        if abs(f.BoundBox.ZMin - z) < 1e-6 and abs(f.BoundBox.ZMax - z) < 1e-6:
            if best is None or f.Area > best[1]:
                best = (i, f.Area)
    return None if best is None else best[0]


def cylinder_faces(shape, radius, tol=1e-6):
    return sum(1 for f in shape.Faces if f.Surface.__class__.__name__ == "Cylinder"
               and abs(f.Surface.Radius - radius) < tol)


def run_step(name, fn):
    """Run one journey step; an exception is recorded as a failed (invalid) step, never swallowed."""
    print("--- step %s" % name, flush=True)
    try:
        return fn()
    except Fallback:
        pass
    except Invalid as exc:
        record(name, "GUI real input", "step could be driven", False, "INVALID: %s" % exc)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        record(name, "GUI real input", "step ran without exception", False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        close_tool()
    return None


def finish(script):
    dump(script)
    print("%s: %d pass, %d fail" % (script.upper(), passed, failed), flush=True)
    if failed:
        raise RuntimeError("%s: %d checks failed" % (script, failed))
