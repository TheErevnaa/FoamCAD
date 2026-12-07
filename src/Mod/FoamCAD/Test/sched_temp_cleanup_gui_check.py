# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2248: the scheduler's foamcad-sched-* folder does not outlive FoamCAD.

Since 2D.2a the pool is the application's (one folder for every document, ``foamcad-sched-<pid>-*``): closing a
document leaves no extra folder, and quitting (`quit_workers.stop_workers`, what aboutToQuit runs) deletes the pool's
folder before it returns (W7-X24: it was deleted on a daemon thread that died at exit).

Run: python Distribution/gui_evidence.py --script Test/sched_temp_cleanup_gui_check.py --skip-build-check
(the session record is the result). The one foamcad-previews-* folder belongs to the running application and is removed at
quit (Manager.close on aboutToQuit); it is not expected to vanish with the last document."""
import glob
import os
import sys
import tempfile
import time
import traceback


def main():
    os.environ["FOAMCAD_EXECUTION"] = "scheduled"
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    passed = failed = 0

    def check(label, ok):
        nonlocal passed, failed
        passed += int(bool(ok))
        failed += int(not ok)
        print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def pump(done, timeout):
        end = time.time() + timeout
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.01)
        return done()

    def sched_dirs():
        # this process's folders only: other FoamCAD sessions on the machine make their own
        from Host.worker_pool import root_prefix
        return set(glob.glob(os.path.join(tempfile.gettempdir(), root_prefix() + "*")))

    try:
        from Gui.commands import invoke, session
        from Gui import job_host
        from foamcad.facade.envelope import Quantity

        before = sched_dirs()
        for round_ in range(3):
            doc = FoamApp.newDocument("Leak%d" % round_)
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)
            session(doc)
            seen = []
            invoke("CAD.PRIMITIVE.CREATE", then=seen.append, kind="box", name="B", length=Quantity(5.0, "mm"),
                   width=Quantity(5.0, "mm"), height=Quantity(5.0, "mm"))
            check("round %d: scheduled op ran" % round_, pump(lambda: bool(seen), 120))
            root = str(job_host.host().pool.root)
            check("round %d: the application pool's folder exists while FoamCAD runs (%s)" % (round_, root),
                  os.path.isdir(root) and root in sched_dirs())
            FoamApp.closeDocument(doc.Name)
            app.processEvents()
            left = sched_dirs() - before - {root}
            check("round %d: closing the document leaves no folder of its own (left: %s)" % (round_, sorted(left)),
                  not left)
        check("no document pool entry is left", not job_host.host().entries)
        from Gui.quit_workers import stop_workers
        problems = stop_workers()
        check("quitting deletes the pool folder before it returns (%s, problems %s)" % (root, problems),
              not os.path.exists(root) and not problems)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("fixture completes without exception", False)
    print("SCHED TEMP CLEANUP GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "sched_temp_cleanup_gui_check"):
    sys.exit(main())
