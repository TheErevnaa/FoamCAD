# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1521 reproduction attempt (Auto-Prep first click shows no dock).

N9-11b green5 once showed no Options dock after the first Auto-Prep click; the suspect was the check's own
``_dispose_existing()``, not the product.  This check clicks the real Prepare-tab Auto-Prep button as the FIRST
action on a fresh document, many times, in two variants:

  clean     - nothing disposed before the click (the product path a person takes);
  disposed  - ``_dispose_existing()`` runs right before the click (the harness path of green5).

A round PASSes when the FoamCADOptions dock is visible within 3 s of the click.  Every round is printed, so the
record shows whether a failure follows the harness variant (BUG-1521 retired as a harness artefact) or also
appears in ``clean`` (a product defect to fix).  Rounds: FOAMCAD_BUG1521_ROUNDS (default 15).
"""
import os
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import _autoprep_fixture as fx

    rounds = int(os.environ.get("FOAMCAD_BUG1521_ROUNDS", "15"))
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = 0

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def dock_visible():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock is not None and dock.isVisible()

    def wait_dock(limit=3.0):
        end = time.time() + limit
        while time.time() < end:
            app.processEvents()
            if dock_visible():
                return True
            time.sleep(0.05)
        return False

    FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    try:
        from Gui.options_host import _dispose_existing
    except Exception:  # noqa: BLE001
        _dispose_existing = None
    for variant in ("clean", "disposed"):
        for n in range(rounds):
            doc = FoamApp.newDocument("Bug1521_%s_%d" % (variant, n))
            try:
                obj = fx.build(doc)
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, obj.Name)
                settle(0.4)
                if variant == "disposed" and _dispose_existing is not None:
                    _dispose_existing()
                    settle(0.2)
                button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PrepAuto")
                if button is None:
                    raise RuntimeError("Auto-Prep ribbon button not found")
                button.click()
                shown = wait_dock()
                print("[%s] round %s %d: dock visible=%s" % ("PASS" if shown else "FAIL", variant, n, shown), flush=True)  # gui_evidence counts [PASS]/[FAIL]
                passed += int(shown)
                failed += int(not shown)
                if not shown:
                    window.grab().save(str(Path(os.environ.get("TEMP", ".")) / ("bug1521-%s-%d.png" % (variant, n))))
            except Exception:
                traceback.print_exc()
                print("[FAIL] round %s %d raised" % (variant, n), flush=True)
                failed += 1
            finally:
                if _dispose_existing is not None:
                    try:
                        _dispose_existing()
                    except Exception:  # noqa: BLE001
                        pass
                if FoamApp.getDocument(doc.Name):
                    FoamApp.closeDocument(doc.Name)
                settle(0.3)
    print("BUG1521 REPRO: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug1521_autoprep_first_click_gui_check"):
    sys.exit(main())
