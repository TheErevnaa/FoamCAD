# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-K, BUG-3068 (Medium): the MCP input tools answer a QMessageBox.question (live).

Baseline fault (P24-W1H-001, Assembly "Delete occurrence"): with the question open, ``input_keys`` was refused as
outside_modal, a bare ``input_pointer item="OK"`` left it open with INTERNAL_FAILURE "already deleted", and a second
click hung the session. Acceptance: keys and a bare item click answer the message box (or are refused with a clear
reason), never "already deleted", never a hang.

The question is asked exactly as Delete occurrence asks it (QMessageBox.question on the main window, Ok | Cancel,
default Cancel), from a GUI-thread timer, so it runs in its own nested loop as from a ribbon click. Its answer is
recorded by the asking code; nothing here calls on_gui while it is open.
Run: python <gui_slot.py> <token> --runtime e --script Test/bug3068_msgbox_input_p24_gui_check.py ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ANSWERS = []
TITLE = "Delete occurrence"


def question():
    import FoamGui
    from PySide6 import QtWidgets

    box = QtWidgets.QMessageBox
    answer = box.question(FoamGui.getMainWindow(), TITLE, "Delete Part from Assembly? The sources stay.",
                          box.Ok | box.Cancel, box.Cancel)
    ANSWERS.append("Ok" if answer == box.Ok else "Cancel" if answer == box.Cancel else str(answer))


def ask(_doc):
    """Ask from a GUI-thread timer."""
    from PySide6 import QtCore

    QtCore.QTimer.singleShot(0, question)


def asker(_doc):
    """A dock with a button that asks when clicked, as a ribbon command asks from its click."""
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    window = FoamGui.getMainWindow()
    if window.findChild(QtWidgets.QDockWidget, "P24AskDock") is None:
        dock = QtWidgets.QDockWidget("P24 ask", window)
        dock.setObjectName("P24AskDock")
        button = QtWidgets.QPushButton("Delete occurrence...", dock)
        button.setObjectName("P24AskButton")
        button.clicked.connect(question)
        dock.setWidget(button)
        window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
    window.findChild(QtWidgets.QDockWidget, "P24AskDock").show()


def is_open(st):
    return any(d.get("title") == TITLE for d in st.get("dialogs") or ())


def open_question(live, lane, label, how):
    """Ask (from a timer, or from an input_pointer click on a button), then wait (ui_state only) until the
    message box is the modal dialog."""
    before = len(ANSWERS)
    if how == "timer":
        live.gui(ask)
    else:  # the click's release is still being handled while the question is open (BUG-2918)
        lane.note("%s: asking click %s" % (label, str(live.ptr(action="click", widget="P24AskButton",
                                                                wait_ms=500))[:300]))
    end = time.monotonic() + 20
    while time.monotonic() < end:
        st = live.ui()
        if is_open(st):
            return before
        time.sleep(0.3)
    lane.check(False, "%s: the question opens" % label, st)
    live.ptr(action="click", widget="qt_msgbox_buttonbox", item="Cancel", wait_ms=800)  # never leave it open
    return None


def answered(live, before, want=None):
    """(answer, still open) once the question was answered or 10 s passed."""
    end = time.monotonic() + 10
    while len(ANSWERS) <= before and time.monotonic() < end:
        time.sleep(0.2)
    st = live.ui()
    return (ANSWERS[before] if len(ANSWERS) > before else None), is_open(st)


def no_deleted(reply):
    return "already deleted" not in str(reply)


def scenario(live, lane):
    cases = [
        ("input_keys Return (the default button, Cancel)", lambda: live.keys("Return", wait_ms=800), "Cancel"),
        ("input_keys Escape", lambda: live.keys("Escape", wait_ms=800), "Cancel"),
        ("input_keys Tab, Return (focus moves to the other button)",
         lambda: (live.keys("Tab", wait_ms=300), live.keys("Return", wait_ms=800))[1], "Ok"),
        ("input_pointer item=OK without a widget", lambda: live.ptr(action="click", item="OK", wait_ms=800), "Ok"),
        ("input_pointer item=Cancel without a widget",
         lambda: live.ptr(action="click", item="Cancel", wait_ms=800), "Cancel"),
        ("input_pointer widget=qt_msgbox_buttonbox item=OK",
         lambda: live.ptr(action="click", widget="qt_msgbox_buttonbox", item="OK", wait_ms=800), "Ok"),
    ]
    live.gui(asker)
    for how, (label, send, want) in [(how, case) for how in ("timer", "click") for case in cases]:
        label = "%s (asked from a %s)" % (label, how)
        before = open_question(live, lane, label, how)
        if before is None:
            continue
        reply, err = send()
        lane.note("%s: reply %s" % (label, str(reply)[:400]))
        lane.check(no_deleted(reply), "%s: never 'already deleted'" % label, reply)
        answer, still_open = answered(live, before)
        lane.check(not err and answer == want and not still_open,
                   "%s: answers the question with %s and closes it" % (label, want),
                   "error=%s answer=%s open=%s reply=%s" % (err, answer, still_open, str(reply)[:200]))
        if still_open:  # leave no dialog behind for the next case
            live.ptr(action="click", widget="qt_msgbox_buttonbox", item="Cancel", wait_ms=800)
            answered(live, before)
    # a second click after the question closed: a clear refusal at once, never a hang
    began = time.monotonic()
    reply, err = live.ptr(action="click", item="OK", wait_ms=800)
    lane.check(err and no_deleted(reply) and time.monotonic() - began < 30,
               "item=OK with no dialog open: refused at once with a reason (%.1f s)" % (time.monotonic() - began),
               reply)
    st = live.ui()
    lane.check("dialogs" in st and not is_open(st), "no dialog is left open", st.get("dialogs"))


L.run(scenario, "bug3068_msgbox_input_p24_gui_check", timeout=600)
