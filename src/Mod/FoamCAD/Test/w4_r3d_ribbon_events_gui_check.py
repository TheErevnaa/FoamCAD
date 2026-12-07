# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 R3-D BUG-1722: the ribbon follows state changes by events, not by the idle poll.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh R3-D gui Test/w4_r3d_ribbon_events_gui_check.py r3d_ribbon
Oracle: Plan/artifacts/plan015-W4-20261024/R3-D/ORACLE.md section 3 (declared before the run).

The idle safety net is switched off for the whole run (`_IDLE_REFRESH_TICKS` set to a value no run can reach), so
only events can refresh the ribbon. After each state change that raises no selection signal and does not change the
activity stamp's document/undo/selection fields, every ribbon button must agree with the command it mirrors (the native
QAction's enabled state, or the registered command's IsActive when it has no action) within 1.0 s. A scenario counts
only if at least one button's expected state actually changed (otherwise it proves nothing and is reported as such).
Route: GUI session, state changes made through the API (no GUI input exists for them), read back from the widgets.
"""
import os
import tempfile
import time
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtWidgets

import w4_n9_22_lib as L
from w4_n9_22_lib import record, run_step, wait

L.OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_r3d_ribbon_events_gui_check"))
ROUTE = "GUI session; state changed through the API, ribbon widgets read back (poll disabled)"
WINDOW = 1.0


def buttons():
    from Gui import ribbon

    dock = ribbon._SHELL[0]
    out = []
    for b in dock.findChildren(QtWidgets.QToolButton):
        name = getattr(b, "_foamcad_action_name", "")
        if name and not name.startswith(("ui:", "wb:")):
            out.append((name, b))
    return out


def command_on(name, action):
    """The command's own state: its native QAction, else the registered command's IsActive; a Drafting tool that
    acts on a selection also waits for one of its kind (BUG-991, the ribbon's documented gate)."""
    from Gui import ribbon

    on = None
    try:
        if action is not None:
            on = bool(action.isEnabled())
    except RuntimeError:
        on = None
    if on is None:
        on = bool(ribbon._registered_enabled(name))
    return on and not ribbon._draft_selection_reason(name)


def expected(name, button):
    """P24 1-I r4 (BUG-3174): the oracle follows the ribbon's rules that came after it was written: the BUG-991
    Drafting selection gate, and BUG-3071 (a menu button stays enabled while a variant in its drop-down is, so
    Exit Isolation under Isolate, Show All under Show, Hold Rebuild under Edit Sketch stay reachable). Each
    variant is read from its own command, never from the ribbon's copy of it."""
    if command_on(name, getattr(button, "_foamcad_action", None)):
        return True
    menu = getattr(button, "_foamcad_menu", None)
    try:
        entries = [a for a in menu.actions() if not a.isSeparator()] if menu is not None else []
    except RuntimeError:
        entries = []
    for entry in entries:
        variant = getattr(entry, "_foamcad_action_name", "")
        if variant and not variant.startswith(("ui:", "wb:")) and \
                command_on(variant, getattr(entry, "_foamcad_action", None)):
            return True
    return False


def snapshot():
    return {name: expected(name, b) for name, b in buttons()}


def stale():
    return sorted(name for name, b in buttons() if b.isEnabled() != expected(name, b))


def scenario(label, change, undo_change):
    """Apply *change*; wait for the native actions to settle; measure how long the ribbon disagrees with them."""
    before = snapshot()
    change()
    start = time.monotonic()
    wait(350)  # FoamCAD's own action timer (150 ms) has run by now
    after = snapshot()
    moved = sorted(n for n in after if before.get(n) != after[n])
    seen = time.monotonic() - start
    bad = stale()
    while bad and time.monotonic() - start < WINDOW:
        wait(50)
        bad = stale()
    elapsed = time.monotonic() - start
    ok = not bad and bool(moved)
    why = ("no button's expected state changed; the scenario proves nothing" if not moved else
           ("%d button(s) still disagree after %.2f s: %s" % (len(bad), elapsed, ", ".join(bad[:6])) if bad else
            "%d button(s) changed (%s) and the ribbon agreed after %.2f s" % (len(moved), ", ".join(moved[:6]), elapsed)))
    record(label, ROUTE, "every ribbon button == its command within %.1f s, >= 1 button changed" % WINDOW, ok, why)
    undo_change()
    wait(350)
    for _ in range(20):
        if not stale():
            break
        wait(50)
    return ok


def main():
    from Gui import ribbon

    old = ribbon._IDLE_REFRESH_TICKS
    ribbon._IDLE_REFRESH_TICKS = 10 ** 9  # the idle poll can never fire during this run
    try:
        doc = L.new_doc("R3DRibbonEvents")
        wait(600)
        record("baseline: the ribbon agrees with its commands before any change", ROUTE, "no stale button",
               not stale(), "stale: %s" % ", ".join(stale()[:8]))

        holder = {}

        # save: the document's modified flag and file name change
        path = str(Path(tempfile.gettempdir()) / "r3d_ribbon_events.FCStd")
        scenario("E1 the document is saved to a file (no selection, no undo step)", lambda: doc.saveAs(path),
                 lambda: None)

        # a sketch is opened for editing and left again
        def new_sketch():
            sk = doc.addObject("Sketcher::SketchObject", "EvSketch")
            doc.recompute()
            holder["sk"] = sk
        new_sketch()

        def edit_on():
            FoamGui.ActiveDocument.setEdit(holder["sk"].Name)

        def edit_off():
            FoamGui.ActiveDocument.resetEdit()
        scenario("E2 a sketch is opened for editing", edit_on, edit_off)
        wait(400)

        # the idle window: nothing happens, nothing may refresh (the poll is gone, not just slower)
        calls = []
        orig = ribbon._sync_active_tab
        ribbon._sync_active_tab = lambda w: (calls.append(1), orig(w))[1]
        try:
            wait(3000)
        finally:
            ribbon._sync_active_tab = orig
        record("E3 idle 3 s with nothing happening: no full refresh", ROUTE, "0 full refreshes", len(calls) == 0,
               "%d full refresh(es)" % len(calls))
        try:
            FoamApp.closeDocument(doc.Name)
            Path(path).unlink()
        except Exception:  # noqa: BLE001
            pass
    finally:
        ribbon._IDLE_REFRESH_TICKS = old


run_step("ribbon events", main)
L.finish("w4_r3d_ribbon_events_gui_check")
