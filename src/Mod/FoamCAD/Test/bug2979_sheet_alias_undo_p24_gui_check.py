# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-H, BUG-2979/3090 (Medium): the spreadsheet toolbar Alias field makes one undo step; Esc restores.

Baseline fault (PLAN-023A F-param-002): typing an alias in the sheet view's Alias field and leaving it set the alias
with no undo step (Ctrl+Z removed the sheet instead), and Esc committed the typed text on focus loss.
Acceptance (PLAN-024 wave 1, lane 1-H and round 2): alias + Enter = one "Set alias" undo step and the keyboard goes
back to the cells; one Ctrl+Z removes the alias (undo count down by one) and Ctrl+Y restores it; Esc restores the old
alias with 0 undo steps. The commit is in the stock spreadsheet view (core patch
``core-patch-BUG-2979-spreadsheet-alias.diff``), which hands the keyboard back to the cells after Enter and Esc.

BUG-3090/3091 (round 2): another live session can take the OS foreground. When the window is deactivated while the
field holds typed text, Qt finishes the edit on that focus loss (the alias is committed before Enter, or instead of
Esc), and the input tools then give the field the keyboard back, so a later Ctrl+Z is the field's own text undo
(audit runs r4/r6 au4_2979: the Return reply shows activations=1 and focus_restored=cellAlias). Such an attempt
does not test Enter or Esc: an edit is judged only when the input replies of its keys report
them delivered with no window activation and no focus restore on the way; otherwise it is retried on a fresh cell,
and after ``ATTEMPTS`` disturbed attempts the case prints a ``[SKIP] ... rerun`` line (INCONCLUSIVE), never a
verdict. A Ctrl+Z / Ctrl+Y that its reply reports undelivered is sent again; a delivered one is judged.

Steps (input tools; the sheet, its view, the current cell and the old alias of the Esc case are fixture set-up):
click the Alias field, Ctrl+A, type ``myaliasN`` + Enter, Ctrl+Z, Ctrl+Y; on another cell with alias ``oldN``: click
the Alias field, Ctrl+A, type ``abortmeN`` + Esc, then click the cells. N is the attempt (aliases are unique).
Run: python <gui_slot.py> <token> --runtime b --script Test/bug2979_sheet_alias_undo_p24_gui_check.py ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ATTEMPTS = 6


def make_sheet(doc):
    import FoamGui
    doc.openTransaction("Create sheet")
    sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
    doc.commitTransaction()
    doc.recompute()
    FoamGui.getDocument(doc.Name).getObject(sheet.Name).doubleClicked()  # opens the sheet view
    return sheet.Name


def go_to(cell, alias=None):
    """Fixture: make *cell* the current cell, first giving it *alias* in its own transaction when asked."""
    def run(doc):
        import FoamGui
        if alias is not None:
            doc.openTransaction("Fixture alias")
            doc.getObject("Sheet").setAlias(cell, alias)
            doc.commitTransaction()
            doc.recompute()
        view = FoamGui.activeView()
        view.setCurrentIndex(cell)
        return type(view).__name__
    return run


def state(cell):
    def read(doc):
        return doc.getObject("Sheet").getAlias(cell), len(doc.UndoNames), list(doc.UndoNames[:3])
    return read


def alias_field(_doc):
    """BUG-4372: the text of the sheet view's Alias field (it kept the undone alias until the cell was reselected)."""
    import FoamGui
    from PySide6 import QtWidgets
    fields = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QLineEdit, "cellAlias") if w.isVisible()]
    return fields[0].text() if len(fields) == 1 else None


def delivered(reply):
    """The input reply says all its events arrived."""
    out, err = reply
    out = out if isinstance(out, dict) else {}
    return not err and not out.get("error") and out.get("completed") is not False


def quiet(reply):
    """Delivered, and with no window activation and no focus restore on the way (BUG-3091)."""
    out = reply[0] if isinstance(reply[0], dict) else {}
    return delivered(reply) and not out.get("activations") and not out.get("focus_restored")


def focus_of(reply):
    out = reply[0] if isinstance(reply[0], dict) else {}
    focus = out.get("focus") or {}
    return str(focus.get("objectName") or focus.get("class") or "")


def brief(reply):
    out = reply[0] if isinstance(reply[0], dict) else {}
    keep = ("completed", "activations", "focus_restored", "error", "code", "reason")
    return dict({k: out.get(k) for k in keep if out.get(k)}, focus=focus_of(reply))


def edit_alias(live, text, final_key):
    """Click the Alias field (this activates the window and the field), select all, then type *text* and press
    *final_key* in one input call (one gate fewer for another session's activation to fall into).
    Returns (undisturbed, replies)."""
    click = live.ptr(action="click", widget="cellAlias", wait_ms=300)
    if not delivered(click) or focus_of(click) != "cellAlias":
        return False, [click]
    replies = [live.keys("Ctrl+A", wait_ms=150), live.keys(final_key, text=text, wait_ms=1200)]
    return all(quiet(r) for r in replies), [click] + replies


def action_enabled(name):
    def read(_doc):
        import FoamGui
        return FoamGui.Command.get(name).getAction()[0].isEnabled()
    return read


def send_key(live, key, wait_ms=1500):
    """A document-level key, sent again while its reply says it was not delivered (then nothing happened).

    ``wait_ms`` is only the longest wait for delivery: the call returns as soon as the events are handled. The
    main window re-enables Undo/Redo on its 150 ms action timer, so a Ctrl+Y sent at once after a Ctrl+Z meets a
    still-disabled Redo and its shortcut does nothing (W1-H2 diag ``dbg_redo_timer``). The key is sent once its
    command's action is enabled, as a person sees the button enabled, within 3 s."""
    command = {"Ctrl+Z": "Std_Undo", "Ctrl+Y": "Std_Redo"}.get(key)
    end = time.monotonic() + 3
    while command and not live.gui(action_enabled(command)) and time.monotonic() < end:
        time.sleep(0.1)
    for _ in range(3):
        reply = live.keys(key, wait_ms=wait_ms)
        if delivered(reply):
            return True, reply
        time.sleep(1.0)
    return False, reply


def enter_case(live, lane):
    for attempt in range(ATTEMPTS):
        cell = "A%d" % (attempt + 1)
        live.gui(go_to(cell))
        a0, n0, _ = live.gui(state(cell))
        alias = "myalias%d" % attempt  # an alias is unique in a sheet: a disturbed attempt may have set the last one
        ok, replies = edit_alias(live, alias, "Return")
        a1, n1, names1 = live.gui(state(cell))
        lane.note("Enter attempt %d on %s: undisturbed=%s replies %s; alias %r -> %r, undo %s -> %s %s" % (
            attempt, cell, ok, [brief(r) for r in replies], a0, a1, n0, n1, names1))
        if not ok:
            continue
        lane.check(a1 == alias, "alias + Enter sets the alias", repr(a1))
        lane.check(n1 == n0 + 1 and names1[:1] == ["Set alias"], "alias + Enter makes one 'Set alias' undo step",
                   "%s -> %s %s" % (n0, n1, names1))
        lane.check(focus_of(replies[-1]) == "cells", "after Enter the keyboard is back on the cells",
                   focus_of(replies[-1]))
        sent, reply = send_key(live, "Ctrl+Z")
        a2, n2, names2 = live.gui(state(cell))
        lane.note("Ctrl+Z: %s; alias %r, undo %s %s" % (brief(reply), a2, n2, names2))
        if not sent:
            print("[SKIP] BUG-2979 Ctrl+Z was not delivered (%s); INCONCLUSIVE, rerun" % brief(reply), flush=True)
            return
        lane.check(a2 is None and n2 == n1 - 1, "one Ctrl+Z removes the alias (undo count down by one)",
                   "%r undo %s -> %s %s" % (a2, n1, n2, names2))
        shown = live.gui(alias_field)
        lane.check(shown == "", "BUG-4372: after Ctrl+Z the Alias field is empty", repr(shown))
        sent, reply = send_key(live, "Ctrl+Y")
        a3, n3, names3 = live.gui(state(cell))
        lane.note("Ctrl+Y: %s; alias %r, undo %s %s" % (brief(reply), a3, n3, names3))
        if not sent:
            print("[SKIP] BUG-2979 Ctrl+Y was not delivered (%s); INCONCLUSIVE, rerun" % brief(reply), flush=True)
            return
        lane.check(a2 is None and a3 == alias and n3 == n1, "Ctrl+Y restores the alias (after the Ctrl+Z removed it)",
                   "%r undo %s %s" % (a3, n3, names3))
        shown = live.gui(alias_field)
        lane.check(shown == alias, "BUG-4372: after Ctrl+Y the Alias field shows the alias again", repr(shown))
        return
    print("[SKIP] BUG-2979 alias + Enter: every attempt was disturbed by a window activation; INCONCLUSIVE, rerun",
          flush=True)


def esc_case(live, lane):
    for attempt in range(ATTEMPTS):
        cell = "C%d" % (attempt + 1)
        old = "old%d" % attempt
        live.gui(go_to(cell, alias=old))
        a0, n0, _ = live.gui(state(cell))
        ok, replies = edit_alias(live, "abortme%d" % attempt, "Escape")
        live.ptr(action="click", widget="cells", point=[120, 80], wait_ms=600)  # focus leaves the field
        a1, n1, names1 = live.gui(state(cell))
        lane.note("Esc attempt %d on %s: undisturbed=%s replies %s; alias %r -> %r, undo %s -> %s %s" % (
            attempt, cell, ok, [brief(r) for r in replies], a0, a1, n0, n1, names1))
        if not ok:
            continue
        lane.check(a0 == old and a1 == old, "Esc restores the old alias", "%r -> %r" % (a0, a1))
        lane.check(n1 == n0, "Esc makes no undo step", "%s -> %s %s" % (n0, n1, names1))
        live.shot("after-esc")
        return
    print("[SKIP] BUG-2979 alias + Esc: every attempt was disturbed by a window activation; INCONCLUSIVE, rerun",
          flush=True)


def scenario(live, lane):
    live.gui(make_sheet)
    time.sleep(1.0)
    lane.note("active view: %s" % live.gui(go_to("A1")))
    enter_case(live, lane)
    esc_case(live, lane)


L.run(scenario, "bug2979_sheet_alias_undo_p24_gui_check")
