# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 10 (live GUI), session 2 of 2: the next launch on the same profile offers the recovery that
``p27s11c_r10_recovery_seed_check.py`` left (BUG-4347 (b) replay part).

Launch with the same ``FOAMCAD_GUI_PROFILE=real FOAMCAD_USER_HOME=<folder>`` as session 1 (the keep switch is not
needed here). FOAMCAD_DISABLE_RECOVERY_PROMPT must not be set. The check opens no document (that would make the
start-up offer stay quiet) and waits for FoamCAD's own start-up discovery to offer the checkpoint in the status bar.
Since BUG-4653 (owner, 2026-12-09) start-up opens no recovery dialog (BUG-4981): the check sees that none came, clicks
the button, and answers "Later" in the dialog, which keeps the checkpoint on offer.

It needs session 1 on the same profile first, so run_checks skips it by design, like session 1 (BUG-4445). Run, after
session 1, with the same new folder::

    FOAMCAD_GUI_PROFILE=real FOAMCAD_USER_HOME=<same folder> \
        python Distribution/gui_evidence.py --script Test/p27s11c_r10_recovery_offer_check.py

Started without session 1's checkpoint in the profile, it fails at once and says so.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import time

DOC = "R10Recover"
FAILED = []


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""), flush=True)
    if not ok:
        FAILED.append(label)
    return ok


def pump_until(predicate, seconds):
    from PySide6 import QtWidgets
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.05)
    return bool(predicate())


def main():
    import FoamApp
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui import recovery_dialog

    print("  FOAMCAD_USER_HOME=%s  UserAppData=%s  pid=%d" % (
        os.environ.get("FOAMCAD_USER_HOME", ""), FoamApp.getUserAppDataDir(), os.getpid()), flush=True)
    check("FOAMCAD_DISABLE_RECOVERY_PROMPT is not set", os.environ.get("FOAMCAD_DISABLE_RECOVERY_PROMPT") != "1")
    from Gui import autosave
    seeded = [r.file for r in autosave.recovery_store().pending().records if r.document == DOC]
    if not check("session 1 (p27s11c_r10_recovery_seed_check.py) left a %s checkpoint on offer in this profile" % DOC,
                 bool(seeded), seeded or "none: run session 1 first with the same FOAMCAD_USER_HOME"):
        return

    def dialog():
        found = recovery_dialog._DIALOG[0]
        return found if found is not None and found.isVisible() else None

    def offered():
        found = recovery_dialog._PROMPT[0]
        return found if found is not None and found.isVisible() else None

    shown = pump_until(lambda: offered() is not None, 90)
    check("BUG-4347 (b): the start-up offers the recovery without any request", shown,
          [w.objectName() for w in _qt_live.top_level_widgets() if w.isVisible()])
    if not shown:
        return
    pump_until(lambda: dialog() is not None, 2)
    check("BUG-4653: the start-up opens no recovery dialog", dialog() is None)
    QtTest.QTest.mouseClick(offered(), QtCore.Qt.LeftButton)
    if not check("a click on the status bar button opens the recovery dialog",
                 pump_until(lambda: dialog() is not None, 30)):
        return
    shown_dialog = dialog()
    check("it is FoamCAD's recovery dialog", shown_dialog.objectName() == "FoamCADRecoveryDialog",
          shown_dialog.objectName())
    rows = []
    table = shown_dialog.table
    for index in range(table.topLevelItemCount()):
        item = table.topLevelItem(index)
        rows.append([item.text(column) for column in range(table.columnCount())])
    print("  rows: %s" % rows, flush=True)
    check("the dialog lists the %s checkpoint left by session 1" % DOC, any(DOC in " ".join(r) for r in rows), rows)
    button = recovery_dialog._PROMPT[0]
    check("the status bar shows 'Recovery available'", button is not None and button.isVisible()
          and "Recovery available" in button.text(), button.text() if button is not None else None)
    later = [b for b in shown_dialog.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") == "Later"]
    if check("the dialog has a Later button", bool(later)):
        later[0].click()
        pump_until(lambda: dialog() is None, 5)
        check("Later closes the dialog", dialog() is None)


if __name__ in ("__main__", "p27s11c_r10_recovery_offer_check"):
    main()
    sys.exit(1 if FAILED else 0)  # BUG-4445: the exit code matches the [FAIL] markers
