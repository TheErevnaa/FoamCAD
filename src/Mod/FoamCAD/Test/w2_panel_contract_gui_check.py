# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-11a: the option contract of the modelling panels, driven by real input.

Run in Distribution/gui_evidence.py. For every in-scope modelling tool and every shared state of
``Gui/panel_contract.py`` (units, sign/direction, symmetric, end condition, add / cut / new body) the
tool is opened from its ribbon button, the option is set by typing, key presses and mouse clicks on the
real widgets (QTest), Done is clicked, and the committed geometry is measured against a closed form.

Input route (stated in every record): ribbon button = real mouse click; numbers = double-click,
Ctrl+A, typed digits, Tab; unit and choice = keyboard on the focused combo; check boxes = mouse click;
Done = mouse click. The SELECTION is made through the API (Gui.Selection.addSelection), not by canvas
picking; canvas picking is the campaign harness's job (Distribution/critical_campaign.py).

Every combination is one row of option_contract.csv (written to FOAMCAD_W2_PANEL_OUT, default next to
this record): tool, shared state, combination, measured, expected, undo steps, verdict. A row that
could not be driven is an invalid row, not a pass.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import csv
import math
import os
import tempfile
import sys
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

_SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SRC))

from Gui import panel as panel_module  # noqa: E402
from Gui import panel_contract as contract  # noqa: E402
from Gui.commands import invoke, session  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

OUT = Path(os.environ.get("FOAMCAD_W2_PANEL_OUT") or
           os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w2_panel_contract_gui_check"))
OUT.mkdir(parents=True, exist_ok=True)
Q = QtCore.Qt
window = FoamGui.getMainWindow()
app = QtWidgets.QApplication.instance()
passed = failed = 0
rows = []
open_docs = []


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


def mm(v):
    return Quantity(float(v), "mm")


def pump(n=10):
    for _ in range(n):
        app.processEvents()


def wait(ms=200):
    QtTest.QTest.qWait(ms)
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


def close(a, b, rel=2e-3, absolute=1e-3):
    return abs(a - b) <= max(absolute, rel * max(1.0, abs(b)))


# ------------------------------------------------------------------ real-input drivers


class Invalid(Exception):
    """The panel could not be driven the way a user would; the row is invalid, not passed."""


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
        raise Invalid("ribbon button %s is not visible and enabled" % action)
    return button


def click_ribbon(action):
    QtTest.QTest.mouseClick(ribbon_button(action), Q.LeftButton)
    wait(300)


def options_dock():
    return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")


def status_text():
    """What the Options card's state line says right now (the card may be gone: empty)."""
    dock = options_dock()
    label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock is not None else None
    return label.text() if label is not None else ""


def open_tool(action):
    click_ribbon(action)
    if not wait_for(lambda: options_dock() is not None and options_dock().isVisible(), 5.0):
        raise Invalid("%s did not open the Options card" % action)
    dock = options_dock()
    timer = getattr(dock, "_foamcad_preview_timer", None)
    for group in (getattr(dock, "_foamcad_groups", {}) or {}).values():
        try:  # expand the disclosure groups with a real click on the toggle, so fields are reachable
            toggle = group[0] if isinstance(group, tuple) else group
            if hasattr(toggle, "isChecked") and not toggle.isChecked():
                QtTest.QTest.mouseClick(toggle, Q.LeftButton, Q.NoModifier, toggle.rect().center())
        except Exception:  # noqa: BLE001 - a group that is not clickable stays as it is
            pass
    pump(5)
    # The card carries what the last case touched (N9-10's carried values), so start every case from
    # the defaults; each case then sets exactly what it tests with real input.
    for name, default in (("reversed", False), ("symmetric", False), ("merge", True), ("swap", False)):
        pair = dock._foamcad_fields.get(name)
        if pair is not None and isinstance(pair[0], QtWidgets.QCheckBox):
            pair[0].setChecked(default)
    for name, default in (("operation", None), ("end_condition", "Dimension"), ("result_policy", "Modify")):
        pair = dock._foamcad_fields.get(name)
        if pair is not None and isinstance(pair[0], QtWidgets.QComboBox):
            box = pair[0]
            box.setCurrentIndex(0 if default is None else max(0, box.findText(default)))
    # BUG-3503: a unit is remembered too (the "angle 1.5708 rad" case leaves Revolve in rad, range +-62.8), so
    # a later "type 90" meant in degrees was refused as out of range and the field kept the typed "9".
    # Every case states its numbers in the base unit (mm / deg, index 0) unless it picks a unit itself.
    for _widget, units in dock._foamcad_fields.values():
        if isinstance(units, QtWidgets.QComboBox) and units.count():
            units.setCurrentIndex(0)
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


def units_of(dock, name):
    pair = dock._foamcad_fields.get(name)
    if pair is None or pair[1] is None:
        raise Invalid("field %s has no unit selector" % name)
    return pair[1]


def type_number(widget, value):
    edit = widget.lineEdit()
    QtTest.QTest.mouseDClick(edit, Q.LeftButton, Q.NoModifier, edit.rect().center())
    QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
    QtTest.QTest.keyClicks(edit, ("%g" % value) if not isinstance(value, str) else value)
    QtTest.QTest.keyClick(edit, Q.Key_Tab)
    pump(8)
    if not close(widget.value(), float(value), 1e-6, 1e-6):
        raise Invalid("typed %r but the field holds %r" % (value, widget.value()))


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
        # A check box only hits on its indicator and text, not on the empty width of the row.
        QtTest.QTest.mouseClick(widget, Q.LeftButton, Q.NoModifier,
                                QtCore.QPoint(8, widget.height() // 2))
        pump(5)
    if widget.isChecked() != state:
        raise Invalid("check box %r did not take the click (enabled %s, visible %s, class %s)"
                      % (widget.text() if hasattr(widget, "text") else "", widget.isEnabled(),
                         widget.isVisibleTo(widget.window()), type(widget).__name__))


def set_length(dock, name, value, unit=None):
    """Pick the unit first (so the shown number converts), then type the number in that unit."""
    if unit is not None:
        pick_combo(units_of(dock, name), unit)
    type_number(field(dock, name), value)


def click_done(dock):
    button = dock._foamcad_apply_button
    QtTest.QTest.mouseClick(button, Q.LeftButton)
    wait(300)


def close_tool():
    dock = options_dock()
    if dock is not None:
        try:
            dock._foamcad_close()
        except Exception:  # noqa: BLE001
            pass
    pump(10)
    FoamGui.Selection.clearSelection()


# ------------------------------------------------------------------ fixtures


def new_doc(name):
    close_tool()
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.activeDocument().activeView().viewAxonometric()
    from Gui.history_observer import install as install_history
    session(doc)
    install_history().reconcile(doc, "fixture " + name)
    open_docs.append(doc)
    return doc


def select(doc, *items):
    FoamGui.Selection.clearSelection()
    for item in items:
        name, _, sub = item.partition(".")
        if sub:
            FoamGui.Selection.addSelection(doc.Name, name, sub)
        else:
            FoamGui.Selection.addSelection(doc.Name, name)
    pump(10)


def sketch(name, w, h, **where):
    return _settled(invoke("CAD.SKETCH.CONSTRAIN", name=name, width=mm(w), height=mm(h), plane="XY",
                  **where)).created[0].identifier


def bodies(doc):
    return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]


def solid_total(doc):
    return sum(o.Shape.Volume for o in bodies(doc))


def bbox_of(doc):
    box = FoamApp.BoundBox()
    for o in bodies(doc):
        box.add(o.Shape.BoundBox)
    return box


# ------------------------------------------------------------------ rows


def record(tool, state, combo, measured, expected, ok, undo, route="ribbon+keyboard+mouse", note="", xfail=None):
    """xfail names an open bug the row is expected to show. It stays in the CSV as XFAIL, not as a pass;
    if the row starts passing the check goes red so the marker is removed."""
    if xfail:
        verdict = "XPASS (fixed? remove xfail)" if ok else "XFAIL " + xfail
        note = note or "known defect " + xfail
    else:
        verdict = "pass" if ok else "FAIL"
    rows.append(dict(tool=tool, shared_state=state, combination=combo, measured=measured,
                     expected=expected, undo_steps=undo, route=route, verdict=verdict, note=note))
    check("%s | %s | %s: %s (want %s), undo steps %s%s" % (tool, state, combo, measured, expected, undo,
                                                          ("  [known defect %s]" % xfail) if xfail else ""),
          (not ok) if xfail else ok)


def invalid_row(tool, state, combo, why):
    rows.append(dict(tool=tool, shared_state=state, combination=combo, measured="", expected="",
                     undo_steps="", route="", verdict="INVALID", note=why))
    check("%s | %s | %s could be driven (%s)" % (tool, state, combo, why), False)


def run_case(tool, state, combo, body, xfail=None):
    """Run *body* (which returns (measured_text, expected_text, ok, undo_steps)); Invalid is an invalid row."""
    try:
        measured, expected, ok, undo = body()
        record(tool, state, combo, measured, expected, ok, undo, xfail=xfail)
    except Invalid as exc:
        invalid_row(tool, state, combo, str(exc))
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        invalid_row(tool, state, combo, "%s: %s" % (type(exc).__name__, exc))
    finally:
        close_tool()


LAST_SAID = [""]  # the Options card's state line right after the last Done


def commit(doc):
    """Click Done (a real mouse click) and return how many undo steps the commit added."""
    dock = options_dock()
    if dock is None:
        raise Invalid("the Options card closed before Done")
    before = doc.UndoCount
    click_done(dock)
    wait_for(lambda: doc.UndoCount != before, 8.0)
    # The transaction opens before the geometry is finished: wait until nothing is left to recompute
    # (a bounded wait; a product that never settles shows up as a failed measurement, not a hang).
    wait_for(lambda: not any("Touched" in o.State for o in doc.Objects), 5.0)
    wait(200)
    LAST_SAID[0] = status_text()
    return doc.UndoCount - before


# ------------------------------------------------------------------ sections


def section_layout():
    """PanelFrame and the creation panel: unit selector per field, state line carries a word and an icon."""
    doc = new_doc("W2PanelCreate")

    def body():
        click_ribbon("FoamCAD_CreationPanel")
        dock = panel_module._find_dock("FoamCADCreationPanel")
        if dock is None:
            raise Invalid("creation panel did not open")
        frame = dock._foamcad_frame
        names = [w.objectName() for w in dock.findChildren(QtWidgets.QWidget)]
        ok = all(n in names for n in ("FoamCADPanelHeading", "FoamCADStateLine", "FoamCADFieldError"))
        spins = dock._foamcad_fields
        # one unit selector per length, in the shared unit list
        ok = ok and all([dock._foamcad_units[k].itemText(i) for i in range(dock._foamcad_units[k].count())]
                        == list(contract.LENGTH_UNITS) for k in spins)
        # 1 in cube typed with real input: length in inches
        for key in ("length", "width", "height"):
            pick_combo(dock._foamcad_units[key], "in")
            type_number(spins[key], 1.0)
        create = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() in ("Done", "Create"))  # D9: Done
        before = doc.UndoCount
        QtTest.QTest.mouseClick(create, Q.LeftButton)
        wait_for(lambda: doc.UndoCount != before, 6.0)
        wait(200)
        solids = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids]
        volume = solids[0].Shape.Volume if solids else -1.0
        state_text = dock._foamcad_status.text()
        icon_ok = frame.state.state == "ready" and not frame.state.icon.pixmap().isNull()
        dock.close()
        return ("volume %.4f, state line %r icon %s" % (volume, state_text, icon_ok),
                "volume 16387.064 (1 in cube), a state line with an icon",
                ok and close(volume, 25.4 ** 3, 1e-6) and icon_ok and bool(state_text), doc.UndoCount - before)

    run_case("Create Box (Exact...)", "units + state line", "1 in x 1 in x 1 in", body)

    def refusal():
        click_ribbon("FoamCAD_CreationPanel")
        dock = panel_module._find_dock("FoamCADCreationPanel")
        if dock is None:
            raise Invalid("creation panel did not open")
        before = doc.UndoCount
        type_number(dock._foamcad_fields["length"], 0.0)
        create = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() in ("Done", "Create"))  # D9: Done
        QtTest.QTest.mouseClick(create, Q.LeftButton)
        wait(400)
        text = dock._foamcad_status.text()
        state = dock._foamcad_frame.state.state
        dock.close()
        return ("state %s, text %r, undo steps %d" % (state, text, doc.UndoCount - before),
                "invalid state with the reason, nothing created",
                state == "invalid" and ("refused" in text.lower() or "not applied" in text.lower()) and doc.UndoCount == before, doc.UndoCount - before)

    run_case("Create Box (Exact...)", "invalid input explained", "length 0", refusal)


def region_names(doc):
    session(doc)
    return sorted(r["display_name"] for r in session(doc).named_regions())


def section_cross_document():
    """Remembered panel state never reaches another document: the Named Regions table belongs to the
    document it was filled for, so Rename in document B cannot be aimed by a row of document A."""
    docs = {}
    for tag in ("A", "B"):
        doc = new_doc("W2Regions" + tag)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Box" + tag, length=mm(10), width=mm(10), height=mm(10)))
        _settled(invoke("SEM.SURFACE.CREATE", name="Inlet" + tag, role="inlet", members=["Box%s.Face1" % tag]))
        docs[tag] = doc

    negative = os.environ.get("FOAMCAD_W2_NEGATIVE") == "1"
    saved = (dict(panel_module._FOLLOWERS), panel_module._selected_sem_id)
    if negative:
        # Negative control: the panel as it was before BUG-1510 (no follower, no document guard), to
        # show this case goes red when the behaviour is missing. Restored after the case.
        panel_module._FOLLOWERS.clear()

        def old_selected_sem_id(dock):
            table = dock._foamcad_tabs.currentWidget()
            row = table.currentRow()
            return table.item(row, 1).data(Q.UserRole) if row >= 0 else None
        panel_module._selected_sem_id = old_selected_sem_id

    def body():
        FoamApp.setActiveDocument(docs["A"].Name)
        pump(10)
        click_ribbon("FoamCAD_NamedRegionsPanel")
        if negative:
            panel_module._FOLLOWERS.clear()
        dock = panel_module._find_dock("FoamCADNamedRegions")
        if dock is None:
            raise Invalid("Named Regions panel did not open")
        table = dock._foamcad_tables["Surfaces"]
        shown_a = [table.item(r, 1).text() for r in range(table.rowCount())]
        FoamApp.setActiveDocument(docs["B"].Name)
        wait(400)  # time for a panel that follows the active document to refresh
        shown_b = [table.item(r, 1).text() for r in range(table.rowCount())]
        if table.rowCount() < 1:
            raise Invalid("no region row to act on (%s)" % shown_b)
        before_a, before_b = region_names(docs["A"]), region_names(docs["B"])
        QtTest.QTest.mouseClick(table.viewport(), Q.LeftButton, Q.NoModifier,
                                table.visualItemRect(table.item(0, 1)).center())
        pump(5)
        button = dock.findChild(QtWidgets.QPushButton, "FoamCADRegionsRename")
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        pump(5)
        # A6-02: Rename opens the name cell in place (no prompt); type over it and press Return.
        # BUG-1510 (R4-B): the cell editor is the table's own line edit; app.focusWidget() is None while another
        # window is active (parallel sessions), and the rename is committed through the facade, so wait for it.
        editor = app.focusWidget()
        if not isinstance(editor, QtWidgets.QLineEdit):
            editor = next((e for e in table.viewport().findChildren(QtWidgets.QLineEdit) if e.isVisible()), None)
        if editor is None:
            raise Invalid("Rename opened no name editor in the table")
        editor.selectAll()
        QtTest.QTest.keyClicks(editor, "Renamed")
        QtTest.QTest.keyClick(editor, Q.Key_Return)
        wait_for(lambda: region_names(docs["B"]) != before_b or region_names(docs["A"]) != before_a, 10.0)
        wait(300)
        after_a, after_b = region_names(docs["A"]), region_names(docs["B"])
        # What the user looked at when choosing the row must be what was renamed.
        followed = shown_b == ["InletB"]
        renamed_b = after_b != before_b
        renamed_a = after_a != before_a
        ok = followed and renamed_b and not renamed_a
        return ("table after activating B shows %s (was %s); renamed A=%s B=%s" % (shown_b, shown_a, renamed_a, renamed_b),
                "the table shows B's regions and the rename lands in B; A never changes", ok, 0)

    try:
        run_case("Named Regions", "remembered ids vs document",
                 "activate B, rename row filled for A" + (" (NEGATIVE CONTROL: old behaviour)" if negative else ""),
                 body)
    finally:
        panel_module._FOLLOWERS.update(saved[0])
        panel_module._selected_sem_id = saved[1]


def box_solid(doc, name, size, at=(0, 0, 0)):
    return _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size[0]), width=mm(size[1]),
                  height=mm(size[2]), position=(mm(at[0]), mm(at[1]), mm(at[2])))).created[0].identifier


def face_with_normal(obj, nx, ny, nz):
    for i, f in enumerate(obj.Shape.Faces, 1):
        n = f.normalAt(0, 0)
        if abs(n.x - nx) < 1e-6 and abs(n.y - ny) < 1e-6 and abs(n.z - nz) < 1e-6:
            return i
    raise Invalid("no face with normal %s" % ((nx, ny, nz),))


def describe(dock):
    out = []
    for name, (widget, units) in dock._foamcad_fields.items():
        entry = [name, type(widget).__name__]
        if isinstance(widget, QtWidgets.QComboBox):
            entry.append([widget.itemText(i) for i in range(widget.count())])
            entry.append(widget.currentText())
        elif isinstance(widget, QtWidgets.QAbstractSpinBox):
            entry.append(widget.value())
        elif isinstance(widget, QtWidgets.QCheckBox):
            entry.append(widget.isChecked())
        elif isinstance(widget, QtWidgets.QLineEdit):
            entry.append(widget.text())
        entry.append("units=" + (units.currentText() if units is not None else "none"))
        entry.append("visible" if widget.isVisibleTo(dock.widget()) else "hidden")
        out.append(entry)
    return out


def section_probe():
    """Dump each tool's option widgets on a typical selection (inventory for the contract rows)."""
    for tool, action, setup in (
            ("Pad", "FoamCAD_Pad", "sketch"), ("Revolve", "FoamCAD_Revolve", "sketch"),
            ("Pull", "FoamCAD_Pull", "topface"), ("Hole", "FoamCAD_Hole", "topface"),
            ("Fillet", "FoamCAD_Fillet", "edge"), ("Chamfer", "FoamCAD_Chamfer", "edge"),
            ("Combine", "FoamCAD_DirectCombineMerge", "two")):
        try:
            doc = new_doc("W2Probe" + tool)
            if setup == "sketch":
                select(doc, sketch("Sk", 20, 10, position=(mm(20), mm(0), mm(0))))
            elif setup == "two":
                a, b = box_solid(doc, "A", (20, 20, 20)), box_solid(doc, "B", (20, 20, 10), (10, 0, 0))
                select(doc, a, b)
            else:
                blk = doc.getObject(box_solid(doc, "Block", (20, 20, 20)))
                if setup == "topface":
                    select(doc, "Block.Face%d" % face_with_normal(blk, 0, 0, 1))
                else:
                    select(doc, "Block.Edge%d" % next(i for i, e in enumerate(blk.Shape.Edges, 1)
                                                      if abs(e.BoundBox.ZMin - 20) < 1e-6 and abs(e.BoundBox.ZMax - 20) < 1e-6
                                                      and abs(e.BoundBox.YMin) < 1e-6 and abs(e.BoundBox.YMax) < 1e-6))
            dock = open_tool(action)
            print("PROBE %s: %s" % (tool, describe(dock)), flush=True)
        except Invalid as exc:
            print("PROBE %s invalid: %s" % (tool, exc), flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        finally:
            close_tool()
    check("probe finished", True)


def total_volume(doc):
    from foamcad.facade.dispatch import top_level_objects
    return sum(o.Shape.Volume for o in top_level_objects(doc) if hasattr(o, "Shape") and o.Shape.Solids)


def top_solids(doc):
    from foamcad.facade.dispatch import top_level_objects
    return [o for o in top_level_objects(doc) if hasattr(o, "Shape") and o.Shape.Solids]


def top_bbox(doc):
    box = FoamApp.BoundBox()
    for o in top_solids(doc):
        box.add(o.Shape.BoundBox)
    return box


def fmt(*values):
    return ", ".join("%.4g" % v for v in values)


# ---- Pad / Pocket -----------------------------------------------------------------------------


def pad_case(state, combo, setup, volume, zrange):
    """One Pad on a 20 x 10 profile in the XY plane. *zrange* is a list of acceptable (zmin, zmax)."""
    def body():
        doc = new_doc("W2Pad")
        select(doc, sketch("PadSk", 20, 10))
        dock = open_tool("FoamCAD_Pad")
        setup(dock)
        undo = commit(doc)
        vol, box = solid_total(doc), bbox_of(doc)
        ok = (undo == 1 and close(vol, volume)
              and any(close(box.ZMin, lo, 1e-6, 1e-4) and close(box.ZMax, hi, 1e-6, 1e-4) for lo, hi in zrange))
        return ("volume %.2f, z %.3f..%.3f" % (vol, box.ZMin, box.ZMax),
                "volume %.2f, z %s" % (volume, " or ".join("%g..%g" % r for r in zrange)), ok, undo)
    run_case("Pad", state, combo, body)


def section_pad():
    pad_case("end condition: Dimension", "length 5 mm", lambda d: set_length(d, "length", 5, "mm"),
             1000.0, [(0, 5)])
    pad_case("units", "length 1 in", lambda d: set_length(d, "length", 1, "in"), 200 * 25.4, [(0, 25.4)])
    pad_case("units", "length 0.5 cm", lambda d: set_length(d, "length", 0.5, "cm"), 1000.0, [(0, 5)])

    def reverse(d):
        set_length(d, "length", 5, "mm")
        tick(field(d, "reversed"), True)
    pad_case("sign / direction", "Reverse direction", reverse, 1000.0, [(-5, 0)])

    def symmetric(d):
        set_length(d, "length", 6, "mm")
        tick(field(d, "symmetric"), True)
    pad_case("symmetric", "Both sides (symmetric), length 6", symmetric, 1200.0, [(-3, 3)])

    def two_sides(d):
        pick_combo(field(d, "end_condition"), "Two Sides")
        set_length(d, "length", 4, "mm")
        set_length(d, "length2", 3, "mm")
    pad_case("end condition: Two Sides", "4 + 3 mm", two_sides, 1400.0, [(-3, 4), (-4, 3)])

    def merge_case(merge, free_sketch):
        """Pad a 40 x 40 plate body. free_sketch: a new sketch beside the picked body; otherwise the
        plate's own sketch (which lives in the body) is padded again, 30 mm."""
        def body():
            doc = new_doc("W2PadMerge")
            plate_sk = sketch("PlateSk", 40, 40)
            _settled(invoke("CAD.PAD", profile=plate_sk, length=mm(20), name="Plate", body=True))
            if free_sketch:
                select(doc, bodies(doc)[0].Name, sketch("BossSk", 10, 10, position=(mm(0), mm(0), mm(20))))
                length, want_total = 5, 32500.0
            else:
                select(doc, plate_sk)
                length, want_total = 30, 48000.0
            dock = open_tool("FoamCAD_Pad")
            set_length(dock, "length", length, "mm")
            tick(field(dock, "merge"), merge)
            undo = commit(doc)
            count, vol = len(bodies(doc)), solid_total(doc)
            if not merge and not free_sketch:
                # a body's own sketch cannot make a separate body: refused, with the reason shown
                ok = undo == 0 and count == 1 and close(vol, 32000.0) and bool(LAST_SAID[0])
                return ("bodies %d, total volume %.2f, undo %d, says %r" % (count, vol, undo, LAST_SAID[0]),
                        "refused: nothing changes and a reason is shown", ok, undo)
            want_count = 1 if merge else 2
            ok = undo == 1 and count == want_count and close(vol, want_total)
            return ("bodies %d, total volume %.2f, %s" % (count, vol,
                                                        [(b.Name, round(b.Shape.Volume)) for b in bodies(doc)]),
                    "bodies %d, total volume %.0f" % (want_count, want_total), ok, undo)
        label = "Merge with body %s, %s" % ("on" if merge else "off",
                                            "free sketch beside a picked body" if free_sketch
                                            else "the body's own sketch")
        run_case("Pad", "result: add / new body", label, body)
    merge_case(True, False)
    merge_case(False, False)
    merge_case(False, True)
    merge_case(True, True)


def pocket_case(state, combo, sketch_z, setup, removal, refused=False):
    """One Pocket on a 40 x 40 x 20 plate (z 0..20) with a 10 x 10 profile at *sketch_z*."""
    def body():
        doc = new_doc("W2Pocket")
        _settled(invoke("CAD.PAD", profile=sketch("PlateSk", 40, 40), length=mm(20), name="Plate", body=True))
        plate = bodies(doc)[0]
        select(doc, plate.Name, sketch("CutSk", 10, 10, position=(mm(0), mm(0), mm(sketch_z))))
        dock = open_tool("FoamCAD_Pocket")
        setup(dock)
        undo = commit(doc)
        removed = 32000.0 - bodies(doc)[0].Shape.Volume
        if refused:
            ok = undo == 0 and close(removed, 0.0) and bool(LAST_SAID[0])
            return ("removed %.2f mm3, undo %d, says %r" % (removed, undo, LAST_SAID[0]),
                    "nothing removed, nothing committed, a reason shown", ok, undo)
        ok = undo == 1 and close(removed, removal)
        return ("removed %.2f mm3" % removed, "removed %.2f mm3" % removal, ok, undo)
    run_case("Pocket", state, combo, body)


def section_pocket():
    pocket_case("end condition: Dimension", "depth 5 mm into the top face", 20,
                lambda d: set_length(d, "depth", 5, "mm"), 500.0)
    pocket_case("units", "depth 0.5 in", 20, lambda d: set_length(d, "depth", 0.5, "in"), 100 * 12.7)

    def reverse(d):
        set_length(d, "depth", 5, "mm")
        tick(field(d, "reversed"), True)
    pocket_case("sign / direction", "Reverse direction (cuts away from the body) is refused", 20, reverse, 0.0,
                refused=True)

    def symmetric(d):
        set_length(d, "depth", 6, "mm")
        tick(field(d, "symmetric"), True)
    pocket_case("symmetric", "Both sides (symmetric), depth 6 at mid-plane", 10, symmetric, 600.0)

    def through(d):
        pick_combo(field(d, "end_condition"), "Through All")
    pocket_case("end condition: Through All", "from the top face", 20, through, 2000.0)


# ---- Revolve ----------------------------------------------------------------------------------


def revolve_oracle(angle_deg, base=None):
    """(volume of the revolved 10 x 10 profile, volume removed from *base*) by plain OCCT, both senses."""
    import Part
    pts = [FoamApp.Vector(x, y, 0) for x, y in ((15, -5), (25, -5), (25, 5), (15, 5), (15, -5))]
    face = Part.Face(Part.makePolygon(pts))
    out = []
    for sense in (1, -1):
        solid = face.revolve(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 1, 0), sense * angle_deg)
        out.append((solid.Volume, base.common(solid).Volume if base is not None else None))
    return out


def revolve_doc(name, with_plate):
    doc = new_doc(name)
    if with_plate:
        _settled(invoke("CAD.PAD", profile=sketch("PlateSk", 40, 40), length=mm(20), name="Plate", body=True))
        plate = bodies(doc)[0]
    profile = sketch("RevSk", 10, 10, position=(mm(20), mm(0), mm(0)))
    select(doc, *([plate.Name] if with_plate else []), profile)
    return doc


def revolve_add_case(state, combo, setup, angle_deg, sense_check=False):
    def body():
        doc = revolve_doc("W2Revolve", False)
        dock = open_tool("FoamCAD_Revolve")
        pick_combo(field(dock, "axis"), "Y")
        setup(dock)
        end = dock._foamcad_fields["end_condition"][0].currentText()
        undo = commit(doc)
        vol, box = solid_total(doc), bbox_of(doc)
        want = revolve_oracle(angle_deg)[0][0]
        ok = undo == 1 and close(vol, want)
        said = "" if ok else ", end %r at Done, says %r" % (end, LAST_SAID[0])
        return ("volume %.2f, z %.2f..%.2f%s" % (vol, box.ZMin, box.ZMax, said), "volume %.2f" % want, ok, undo)
    run_case("Revolve", state, combo, body)


def section_revolve():
    revolve_add_case("end condition: Dimension", "full turn about Y", lambda d: None, 360.0)
    revolve_add_case("end condition: Dimension", "angle 90 deg", lambda d: type_number(field(d, "angle"), 90), 90.0)
    revolve_add_case("units", "angle 1.5708 rad", lambda d: (pick_combo(units_of(d, "angle"), "rad"),
                                                            type_number(field(d, "angle"), 1.5708)), 90.0)
    revolve_add_case("symmetric", "Both sides via end condition Symmetric, angle 90",
                     lambda d: (pick_combo(field(d, "end_condition"), "Symmetric"), type_number(field(d, "angle"), 90)),
                     90.0)

    def sense_pair():
        zs = []
        undos = []
        for reverse in (False, True):
            doc = revolve_doc("W2RevolveSign", False)
            dock = open_tool("FoamCAD_Revolve")
            pick_combo(field(dock, "axis"), "Y")
            type_number(field(dock, "angle"), 90)
            tick(field(dock, "reversed"), reverse)
            undos.append(commit(doc))
            box = bbox_of(doc)
            zs.append((box.ZMin, box.ZMax))
            close_tool()
        a_up, b_up = zs[0][1] > 1e-3, zs[1][1] > 1e-3
        ok = all(u == 1 for u in undos) and a_up != b_up
        return ("default z %.2f..%.2f, reversed z %.2f..%.2f" % (zs[0] + zs[1]),
                "the two senses lie on opposite sides of the profile plane", ok, undos[-1])
    run_case("Revolve", "sign / direction", "Reverse direction flips the sweep", sense_pair)

    def cut_pair():
        removed, undos, said = [], [], []
        for reverse in (False, True):
            doc = revolve_doc("W2RevolveCut", True)
            plate_shape = bodies(doc)[0].Shape.copy()
            before = plate_shape.Volume
            dock = open_tool("FoamCAD_Revolve")
            pick_combo(field(dock, "operation"), "Cut (Groove)")
            pick_combo(field(dock, "axis"), "Y")
            type_number(field(dock, "angle"), 90)
            tick(field(dock, "reversed"), reverse)
            undos.append(commit(doc))
            said.append(LAST_SAID[0])
            removed.append(before - bodies(doc)[0].Shape.Volume)
            close_tool()
        oracle = sorted(c for _, c in revolve_oracle(90, plate_shape))
        # One sense overlaps the plate and must cut exactly what OCCT cuts; the other removes nothing
        # and must be refused with a reason, not committed as an empty edit.
        ok = abs(oracle[1] - oracle[0]) > 1.0
        for r, u, w in zip(removed, undos, said):
            if r > 1e-6:
                ok = ok and u == 1 and close(r, oracle[1], 1e-4, 0.05)
            else:
                ok = ok and u == 0 and bool(w)
        return ("removed default/reversed %.2f / %.2f, undo %s, refusal %r" % (removed[0], removed[1], undos,
                                                                              [w for w, u in zip(said, undos) if u == 0]),
                "one sense cuts %.2f (OCCT oracle), the other removes nothing and is refused with a reason"
                % oracle[1], ok, undos[-1])
    run_case("Revolve", "result: cut from body", "Cut (Groove), both senses", cut_pair)

    def add_on_body():
        doc = revolve_doc("W2RevolveAdd", True)
        dock = open_tool("FoamCAD_Revolve")
        pick_combo(field(dock, "axis"), "Y")
        type_number(field(dock, "angle"), 90)
        undo = commit(doc)
        vol = solid_total(doc)
        import Part
        plate = Part.makeBox(40, 40, 20, FoamApp.Vector(-20, -20, 0))
        want = sorted(plate.fuse(Part.Face(Part.makePolygon(
            [FoamApp.Vector(x, y, 0) for x, y in ((15, -5), (25, -5), (25, 5), (15, 5), (15, -5))])).revolve(
                FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 1, 0), s * 90)).Volume for s in (1, -1))
        ok = undo == 1 and any(close(vol, w) for w in want)
        said = (" (state line: %r)" % LAST_SAID[0]) if undo == 0 else ""
        return ("total volume %.2f%s" % (vol, said), "one of %s (plate fused with the sweep)" % fmt(*want), ok, undo)
    run_case("Revolve", "result: add to body", "Add (Revolution) onto a body", add_on_body)


# ---- Pull -------------------------------------------------------------------------------------


def visible_solids(doc):
    """Solids the user can see. A Pull result keeps a link to its source, so the source is not a
    'top level' object any more, yet New body leaves it standing: count what is shown."""
    return [o for o in doc.Objects
            if hasattr(o, "Shape") and o.Shape.Solids and o.Visibility and "Sketch" not in o.TypeId]


def pull_case(state, combo, setup, volume, zmax, count=1, undo_steps=1, status_has=None):
    def body():
        doc = new_doc("W2Pull")
        blk = doc.getObject(box_solid(doc, "Block", (20, 20, 20)))
        select(doc, "Block.Face%d" % face_with_normal(blk, 0, 0, 1))
        dock = open_tool("FoamCAD_Pull")
        setup(dock)
        if undo_steps == 0:
            before = doc.UndoCount
            click_done(options_dock())
            wait(600)
            undo, said = doc.UndoCount - before, status_text()
        else:
            undo, said = commit(doc), ""
        shown = visible_solids(doc)
        vol = sum(o.Shape.Volume for o in shown)
        box = FoamApp.BoundBox()
        for o in shown:
            box.add(o.Shape.BoundBox)
        n = len(shown)
        ok = undo == undo_steps and close(vol, volume) and close(box.ZMax, zmax, 1e-6, 1e-4) and n == count
        if status_has is not None:
            ok = ok and bool(said) and status_has in said
        tail = (", says %r" % said) if undo_steps == 0 else ""
        return ("volume %.2f, zmax %.3f, solids %d%s" % (vol, box.ZMax, n, tail),
                "volume %.2f, zmax %.3f, solids %d%s" % (volume, zmax, count,
                                                         (", a refusal that says why" if undo_steps == 0 else "")),
                ok, undo)
    run_case("Pull", state, combo, body)


def section_pull():
    pull_case("end condition: Dimension", "distance +5 mm", lambda d: set_length(d, "distance", 5, "mm"), 10000.0, 25.0)
    pull_case("sign / direction", "distance -5 mm (into the body)", lambda d: set_length(d, "distance", -5, "mm"),
              6000.0, 15.0)
    pull_case("units", "distance 1 in", lambda d: set_length(d, "distance", 1, "in"), 8000 + 400 * 25.4, 20 + 25.4)
    pull_case("units", "distance 2 cm", lambda d: set_length(d, "distance", 2, "cm"), 8000 + 400 * 20, 40.0)

    def new_body(d):
        set_length(d, "distance", 5, "mm")
        pick_combo(field(d, "result_policy"), "New body")
    pull_case("result: new body", "Result New body, +5 mm", new_body, 10000.0, 25.0, count=2)

    def join(d):
        set_length(d, "distance", 5, "mm")
        pick_combo(field(d, "result_policy"), "Join")
    pull_case("result: add to body", "Result Join, +5 mm", join, 10000.0, 25.0)

    def cut(d):
        set_length(d, "distance", -5, "mm")
        pick_combo(field(d, "result_policy"), "Cut")
    pull_case("result: cut from body", "Result Cut, -5 mm (into the body)", cut, 6000.0, 15.0)

    def cut_outward(d):
        set_length(d, "distance", 5, "mm")
        pick_combo(field(d, "result_policy"), "Cut")
    pull_case("result: cut from body", "Result Cut, +5 mm (away from the body) is refused", cut_outward,
              8000.0, 20.0, undo_steps=0, status_has="")

    def symmetric(d):
        set_length(d, "distance", 5, "mm")
        tick(field(d, "symmetric"), True)
    # Both sides on the body's own face moves the opposite face out by the same distance too
    # (documented in foamcad/direct/pull_result.py), so 8000 + 2 x 2000.
    pull_case("symmetric", "Both sides, Join, +5 mm (opposite face moves out too)", symmetric, 12000.0, 25.0)


# ---- Combine ----------------------------------------------------------------------------------


def combine_case(operation, volume, swap=False):
    def body():
        doc = new_doc("W2Combine")
        a = box_solid(doc, "A", (20, 20, 20))
        b = box_solid(doc, "B", (20, 20, 10), (10, 0, 0))
        select(doc, a, b)
        dock = open_tool("FoamCAD_DirectCombineMerge")
        pick_combo(field(dock, "operation"), operation)
        if swap:
            tick(field(dock, "swap"), True)
        undo = commit(doc)
        vol, n = total_volume(doc), len(top_solids(doc))
        return ("volume %.2f, solids %d" % (vol, n), "volume %.2f, solids 1" % volume,
                undo == 1 and close(vol, volume) and n == 1, undo)
    state = {"Merge": "result: add to body", "Subtract": "result: cut from body",
             "Intersect": "result: new body"}[operation]
    run_case("Combine", state, "%s%s" % (operation, " (swap)" if swap else ""), body)


def section_combine():
    # A = 20^3 at the origin, B = 20 x 20 x 10 shifted 10 in X: overlap 10 x 20 x 10 = 2000.
    combine_case("Merge", 8000 + 4000 - 2000)
    combine_case("Subtract", 8000 - 2000)
    combine_case("Subtract", 4000 - 2000, swap=True)
    combine_case("Intersect", 2000)


# ---- dress-up: units of the length fields -------------------------------------------------------


def edge_of(obj, zmax_only=True):
    for i, e in enumerate(obj.Shape.Edges, 1):
        b = e.BoundBox
        if abs(b.ZMin - 20) < 1e-6 and abs(b.ZMax - 20) < 1e-6 and abs(b.YMin) < 1e-6 and abs(b.YMax) < 1e-6:
            return i
    raise Invalid("no top-front edge")


def dressup_case(tool, action, setup, delta_removed, state="units"):
    def body():
        doc = new_doc("W2" + tool)
        blk = doc.getObject(box_solid(doc, "Block", (20, 20, 20)))
        select(doc, "Block.Edge%d" % edge_of(blk))
        dock = open_tool(action)
        setup(dock)
        undo = commit(doc)
        removed = 8000.0 - total_volume(doc)
        return ("removed %.3f mm3" % removed, "removed %.3f mm3" % delta_removed,
                undo == 1 and close(removed, delta_removed, 5e-3), undo)
    run_case(tool, state, combo_text(setup), body)


def combo_text(setup):
    return getattr(setup, "label", "units")


def section_dressup():
    r = 0.1 * 25.4  # 0.1 in
    fillet = (1 - math.pi / 4) * r * r * 20
    chamfer = 0.5 * r * r * 20

    def fillet_in(d):
        set_length(d, "radius", 0.1, "in")
    fillet_in.label = "radius 0.1 in"
    dressup_case("Fillet", "FoamCAD_Fillet", fillet_in, fillet)

    def fillet_cm(d):
        set_length(d, "radius", 0.2, "cm")
    fillet_cm.label = "radius 0.2 cm"
    dressup_case("Fillet", "FoamCAD_Fillet", fillet_cm, (1 - math.pi / 4) * 4 * 20)

    def chamfer_in(d):
        set_length(d, "distance", 0.1, "in")
    chamfer_in.label = "distance 0.1 in"
    dressup_case("Chamfer", "FoamCAD_Chamfer", chamfer_in, chamfer)

    def hole_in():
        doc = new_doc("W2Hole")
        blk = doc.getObject(box_solid(doc, "Block", (30, 30, 30)))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block", "Face%d" % face_with_normal(blk, 0, 0, 1), 15, 15, 30)
        pump(10)
        dock = open_tool("FoamCAD_Hole")
        set_length(dock, "diameter", 0.25, "in")
        undo = commit(doc)
        removed = 27000.0 - total_volume(doc)
        want = math.pi * (0.25 * 25.4 / 2) ** 2 * 30
        return ("removed %.3f mm3" % removed, "removed %.3f mm3 (through 30 mm)" % want,
                undo == 1 and close(removed, want, 5e-3), undo)
    run_case("Hole", "units", "diameter 0.25 in, through", hole_in)


def section_wrap():
    """Wrap Envelope: its protected-passage fields take a unit, and the stored passage is in mm."""
    def body():
        doc = new_doc("W2Wrap")
        name = box_solid(doc, "WrapBlock", (20, 20, 20))
        select(doc, name)
        dock = open_tool("FoamCAD_PrepWrap")
        units = dock.findChild(QtWidgets.QComboBox, "FoamCADWrapPassageUnits")
        if units is None:
            raise Invalid("the passage fields have no unit selector")
        pick_combo(units, "in")
        x = dock.findChild(QtWidgets.QDoubleSpinBox, "FoamCADWrapPassageX")
        type_number(x, 1.0)
        add = dock.findChild(QtWidgets.QPushButton, "FoamCADWrapAdd")
        QtTest.QTest.mouseClick(add, Q.LeftButton)
        pump(10)
        listing = dock.findChild(QtWidgets.QListWidget, "FoamCADWrapPassages")
        shown = listing.item(0).text() if listing.count() else ""
        ok = "(25.4," in shown
        return ("passage list shows %r" % shown, "x 1 in stored as 25.4 mm", ok, 0)
    run_case("Wrap Envelope", "units", "passage x = 1 in", body)


def section_section_view():
    """Section view dock: the plane offset takes a unit; the plane the dock states is in mm."""
    def body():
        new_doc("W2Section")
        dock = panel_module.show_section_panel()
        pick_combo(dock._foamcad_offset_units, "in")
        type_number(dock._foamcad_offset, 1.0)
        wait(200)
        said = dock._foamcad_status.text()
        ok = close(panel_module._offset_mm(dock), 25.4) and "25.400 mm" in said
        return ("offset 1 in states %r" % said, "plane stated as 25.400 mm", ok, 0)
    run_case("Section View", "units", "offset 1 in", body)


SECTIONS = [section_layout, section_cross_document, section_pad, section_pocket, section_revolve, section_pull,
            section_combine, section_dressup, section_wrap, section_section_view, section_probe]


def main():
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    only = os.environ.get("FOAMCAD_W2_PANEL_ONLY", "")
    try:
        for section in SECTIONS:
            if only and only not in section.__name__:
                continue
            if not only and section.__name__ == "section_probe":
                continue  # an inventory dump, run on request
            try:
                section()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                check("section %s completes" % section.__name__, False)
    finally:
        prefs.SetBool("BackgroundPreview", background)
        close_tool()
        for doc in open_docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
        if rows:
            with open(OUT / "option_contract.csv", "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    invalid = sum(1 for r in rows if r["verdict"] == "INVALID")
    print("PANEL CONTRACT GUI: %d pass, %d fail, %d rows (%d invalid)" % (passed, failed, len(rows), invalid),
          flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_panel_contract_gui_check"):
    sys.exit(main())
