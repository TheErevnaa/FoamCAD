# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4419 / BUG-4422: Esc while a handle drag is in progress cancels the drag only; the click after Esc acts.

The R21/R22 replays (ERE-3) drove the MCP route: input_pointer press and moves on the Draft angle ring (K01_box
Face3) or the Pull arrow (Face6), input_keys Escape with target "view", then the release. The gesture filter's
BUG-2264 Esc sent a release for the held left button first, which finished the handle drag at the dragged value;
the form's Esc then saw no drag and closed the tool. Here the same calls (input_tools._pointer / _keys, whose keys
are QTest key clicks on the 3D view) run in the live GUI.

Oracles per tool: Esc mid-drag (button down) keeps the tool open and puts the value back; the release keeps it
open with the start value and no undo step; a new drag still moves the value; the next Esc closes the tool, 0 undo
steps. Two Esc presses mid-drag close the tool with nothing applied. After each Esc that closed a tool (with and
without a drag), the first click on a face selects it (BUG-4422).

Run: python Distribution/gui_evidence.py --script Test/bug4419_esc_mid_drag_gui_check.py
"""
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import input_tools, options_host  # noqa: E402

failed = []
TOP = [10.0, 10.0, 20.0]  # the centre of the box's top face (Face6)


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms):
    QtTest.QTest.qWait(ms)


def run(sequence):
    end = time.time() + 10.0
    app = QtWidgets.QApplication.instance()
    while not sequence._done.is_set() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    if sequence.error or sequence.failure:
        print("   input: %s %s" % (sequence.error, sequence.failure), flush=True)
    settle(150)


def pointer(**args):
    run(input_tools._pointer(doc, args))


def escape():
    run(input_tools._keys(doc, {"keys": ["Escape"], "target": "view"}))
    settle(300)


def is_open():
    dock = options_host._find()
    return dock is not None and dock.isVisible()


def handle_row(hid):
    return next((r for r in input_tools._state(doc, {}).get("handles", []) if r.get("id") == hid), None)


def open_tool(tool, face):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name, face)
    options_host.save_options(tool, {})
    Gui.runCommand("FoamCAD_" + tool)
    settle(1000)
    return is_open()


def press_and_move(path):
    pointer(action="press", point=path[0])
    for point in path[1:]:
        pointer(action="move", point=point)
    end = [round(path[-1][0] + (path[-1][0] - path[0][0]) * .5), round(path[-1][1] + (path[-1][1] - path[0][1]) * .5)]
    pointer(action="move", point=end)
    return end


def first_click_selects(label):
    """BUG-4422: the first click after Esc acts (a plain click on the top face selects it)."""
    Gui.Selection.clearSelection()
    settle(200)
    pointer(action="click", point=TOP)
    settle(300)
    picked = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
    check(picked == [(box.Name, ("Face6",))], "%s: the first click after Esc selects the face" % label, picked)
    Gui.Selection.clearSelection()


doc = App.newDocument("Bug4419EscDrag")
box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 20, 20, 20
doc.recompute()
view = Gui.activeDocument().activeView()
view.viewAxonometric()
view.fitAll()
settle(400)

for rep in range(2):
    for tool, face, hid in (("Draft", "Face3", "angle"), ("Pull", "Face6", "distance")):
        name = "%s #%d" % (tool, rep + 1)
        undo0 = doc.UndoCount
        if not check(open_tool(tool, face), "%s opens" % name):
            continue
        row = handle_row(hid)
        if not check(row is not None and row.get("drag_path"), "%s: its %s handle has a drag path" % (name, hid)):
            escape()
            continue
        start = row["value"]
        end = press_and_move(row["drag_path"])
        moved = (handle_row(hid) or {}).get("value")
        check(moved is not None and abs(moved - start) > 1e-6, "%s: the drag moves the value" % name, (start, moved))
        escape()
        row = handle_row(hid)
        check(is_open() and row is not None and abs(row["value"] - start) < 1e-6,
              "%s: Esc mid-drag puts the value back and keeps the tool open" % name,
              (is_open(), row and row["value"], start))
        pointer(action="release", point=end)
        settle(300)
        row = handle_row(hid)
        check(is_open() and row is not None and abs(row["value"] - start) < 1e-6 and doc.UndoCount == undo0,
              "%s: the release keeps the tool open at the start value, no undo step" % name,
              (is_open(), row and row["value"], doc.UndoCount - undo0))
        row = handle_row(hid)
        if row is not None and row.get("drag_path"):
            pointer(action="drag", path=[row["drag_path"][0], row["drag_path"][-1]], steps=8)
            settle(300)
            again = (handle_row(hid) or {}).get("value")
            check(again is not None and abs(again - start) > 1e-6, "%s: a new drag still moves the value" % name,
                  (start, again))
        escape()
        check(not is_open() and doc.UndoCount == undo0, "%s: the next Esc closes the tool, 0 undo steps" % name,
              (is_open(), doc.UndoCount - undo0))
        first_click_selects(name + " after the tool's Esc")

        # two Esc presses with the button still down: the second closes the tool, nothing applied
        if not open_tool(tool, face):
            continue
        row = handle_row(hid)
        end = press_and_move(row["drag_path"])
        escape()
        escape()
        check(not is_open() and doc.UndoCount == undo0, "%s: a second Esc mid-drag closes the tool, nothing applied"
              % name, (is_open(), doc.UndoCount - undo0))
        pointer(action="release", point=end)
        settle(300)
        first_click_selects(name + " after two Esc mid-drag")

        # D9 unchanged: with no drag one Esc closes the tool
        if open_tool(tool, face):
            escape()
            check(not is_open(), "%s: Esc with no drag closes the tool in one press" % name)
            first_click_selects(name + " after a plain Esc")

App.closeDocument(doc.Name)
print("BUG-4419/4422 ESC MID-DRAG: %s failures" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
