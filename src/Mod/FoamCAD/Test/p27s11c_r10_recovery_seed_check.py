# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 10 (live GUI), session 1 of 2: leave a live FoamCAD recovery checkpoint without a kill
(BUG-4347 (b) replay part), on a profile folder that did not exist before the launch (BUG-4436).

Launch (both sessions use the same new folder; see ``p27s11c_r10_recovery_offer_check.py`` for session 2)::

    FOAMCAD_GUI_PROFILE=real FOAMCAD_USER_HOME=<new folder> FOAMCAD_TEST_KEEP_RECOVERY_ON_CLOSE=1 \
        python Distribution/gui_evidence.py --script Test/p27s11c_r10_recovery_seed_check.py

The session checks that the named folder is the profile in use and that FoamCAD.log names it, makes an unsaved
document, lets FoamCAD's own checkpoint timer (interval shortened to 3 s) write a checkpoint, then closes the
document the way ``app_quit discard_unsaved`` does (``native_calls.close_document``). With the test-only switch the
close keeps the checkpoint (not retired) instead of retiring it (BUG-4132).
"""
import os
import sys
import time
from pathlib import Path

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
    from Gui import autosave, history_observer
    from Gui.native_calls import close_document

    home = os.environ.get("FOAMCAD_USER_HOME", "")
    data = FoamApp.getUserAppDataDir()
    print("  FOAMCAD_USER_HOME=%s  UserAppData=%s  pid=%d" % (home, data, os.getpid()), flush=True)
    check("BUG-4436: the profile in use is the FOAMCAD_USER_HOME folder",
          bool(home) and os.path.normcase(os.path.realpath(data)).startswith(
              os.path.normcase(os.path.realpath(home))), (home, data))
    log = Path(data) / "FoamCAD.log"
    if log.is_file():  # only with --write-log / --log-file; gui_evidence starts without (FoamCADCmd test covers it)
        lines = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines()
                 if "User profile:" in line]
        check("BUG-4436: FoamCAD.log in that profile names the profile and its source", any(
            "custom: FOAMCAD_USER_HOME" in line for line in lines), lines)
    else:
        print("  (no FoamCAD.log: this session was started without --write-log)", flush=True)
    if not check("the test-only switch %s=1 is set for this session" % history_observer.KEEP_RECOVERY_ENV,
                 history_observer.keeps_recovery_on_close()):
        return
    if not check("FoamCAD's checkpoint timer is installed", autosave._TIMER[0] is not None):
        return

    store = autosave.recovery_store()
    doc = FoamApp.newDocument(DOC)
    box = doc.addObject("Part::Box", "Box")
    box.Length = 23
    doc.recompute()
    autosave._TIMER[0].setInterval(3000)  # the real timer and slot, sooner than the profile's 4 minutes

    def mine():
        return [r for r in store.scan().records if r.document == DOC]

    written = pump_until(lambda: bool(mine()), 120)
    records = mine()
    check("a FoamCAD checkpoint of %s was written by the timer" % DOC, written,
          [(r.file, r.reason, r.owner) for r in records])
    if not records:
        return
    pump_until(lambda: False, 1.0)
    closed = close_document(DOC)
    pump_until(lambda: DOC not in FoamApp.listDocuments(), 10)
    check("the document was closed unsaved through native_calls.close_document (app_quit's path)",
          closed and DOC not in FoamApp.listDocuments())
    retired = store._retired_identities()
    kept = [r for r in records if store._record_identity(r) not in retired]
    check("BUG-4347 (b): with the switch on, the close kept the checkpoint (not retired)", len(kept) == len(records),
          {"records": len(records), "retired_markers": len(retired)})
    pending = [r for r in store.pending().records if r.document == DOC]
    check("the checkpoint is still on offer from this profile's store", bool(pending), len(pending))
    for record in kept:
        print("  kept: %s/%s owner %s created_ns %s" % (record.document, record.file, record.owner,
                                                        record.created_ns), flush=True)


if __name__ in ("__main__", "p27s11c_r10_recovery_seed_check"):
    main()
    sys.exit(1 if FAILED else 0)  # BUG-4445: the exit code matches the [FAIL] markers
