# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4092 (PLAN-026 P8 on M7), a Pull Radius still relinks after an
upstream sketch edit and its revert.

M7 (a copy of PLAN-026 w4-draft-b): PullRadius001 was authored against the full r16 wall the old PullRadius made by
closing the keyway; since BUG-3599 the keyway stays open, so the first rebuild after an upstream change left
PullRadius001 Invalid "Face1 cannot be relinked".

1. A rebuild from the sketch (Sketch touched, DOC.RECOMPUTE through the broker, as the Recompute button does).
2. The replay's route: Sketch in edit, Constraint13 15 -> 16 (breaks the Revolution), Close; the edit is taken
   back (BUG-3637) and the model rebuilt.

Each must end with every Pull Radius and the Chamfer valid and Body at its authored volume 73177.142 mm^3.
"""
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

FIXTURE = r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w4-draft-b\M7.foamcad"
VOLUME = 73177.141838
CHAIN = ("Revolution", "PullRadius", "PullRadius001", "PullRadius002", "PullRadius003", "Chamfer", "Body")


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def notices():
        for name, module in list(sys.modules.items()):
            log = getattr(module, "NOTICES", None)
            if name.endswith("notices") and hasattr(log, "entries"):
                return [n.text for n in log.entries()]
        return []

    def jobs_done(doc_name, limit=120.0):
        in_flight = None
        for name, module in list(sys.modules.items()):
            if name.endswith("job_host") and hasattr(module, "in_flight"):
                in_flight = module.in_flight
        end = time.time() + limit
        while time.time() < end:
            settle(0.3)
            if in_flight is None or not in_flight(doc_name):
                settle(1.0)  # the guard polls every 100 ms, then the rebuild after its undo
                if in_flight is None or not in_flight(doc_name):
                    return True
        return False

    def broken(doc):
        return [o.Name for o in doc.Objects if not o.isValid()]

    def open_copy(folder, tag):
        path = str(folder / ("M7_%s.foamcad" % tag))
        shutil.copy(FIXTURE, path)
        doc = FoamApp.openDocument(path)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(2.0)
        jobs_done(doc.Name)
        return doc

    def click_close():
        for button in FoamGui.getMainWindow().findChildren(QtWidgets.QPushButton):
            if button.isVisible() and button.text().replace("&", "") == "Close":
                button.click()
                return True
        return False

    def broker():
        return next(m for n, m in list(sys.modules.items()) if n.endswith("native_tasks") and hasattr(m, "run_command"))

    def chain_ok(doc, label):
        states = {n: list(doc.getObject(n).State) for n in CHAIN if doc.getObject(n) is not None}
        check("%s: no Invalid object (%s)" % (label, broken(doc)), not broken(doc))
        check("%s: the Pull Radius chain is rebuilt (%s)" % (label, states),
              all("Touched" not in s and "Invalid" not in s for s in states.values()) and len(states) == len(CHAIN))
        volume = doc.getObject("Body").Shape.Volume
        check("%s: Body volume %.6f is the authored %.6f" % (label, volume, VOLUME), abs(volume - VOLUME) < 1e-3)
        said = [t for t in notices() if "cannot be relinked" in t]
        check("%s: no relink failure was reported (%s)" % (label, said[:1]), not said)

    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug4092-"))
    docs = []
    try:
        doc = open_copy(folder, "rebuild")
        docs.append(doc)
        check("M7 opens valid (%s)" % broken(doc), not broken(doc))
        doc.getObject("Sketch").touch()
        broker().recompute_scheduled(doc)
        check("rebuild: the recompute ends", jobs_done(doc.Name))
        chain_ok(doc, "rebuild")

        doc = open_copy(folder, "revert")
        docs.append(doc)
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit("Sketch")
        settle(1.5)
        sketch = doc.getObject("Sketch")
        check("revert: Constraint13 is 15 (%s)" % sketch.Constraints[12].Value, abs(sketch.Constraints[12].Value - 15) < 1e-9)
        doc.openTransaction("Modify sketch constraints")
        sketch.setDatum(12, FoamApp.Units.Quantity("16 mm"))
        doc.commitTransaction()
        sketch.recompute()
        settle(0.5)
        check("revert: the task panel's Close button is found", click_close())
        check("revert: the closing recompute ends", jobs_done(doc.Name))
        check("revert: Constraint13 is back at 15 (%s)" % sketch.Constraints[12].Value,
              abs(sketch.Constraints[12].Value - 15) < 1e-9)
        undone = [t for t in notices() if "The sketch edit was undone." in t]
        check("revert: BUG-4376 the user is told the edit was undone and why (%s)" % undone[-1:], undone)
        chain_ok(doc, "revert")
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    print("BUG-4092 PULL RADIUS RELINK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug4092_pull_radius_relink_gui_check"):
    sys.exit(main())
