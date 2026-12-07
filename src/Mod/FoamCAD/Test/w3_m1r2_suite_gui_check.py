# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-M1R2, the small live checks in ONE GUI session.

GUI runs queue on GUI.lock, so the arm (BUG-1551/1573), window-minimum (BUG-1542) and export-undo (BUG-1570)
checks run back to back here; each is also runnable alone. A section that raises counts as a failure.
"""
import importlib.util
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
SECTIONS = ("w3_m1r2_arm_gui_check", "w3_m1r2_window_min_gui_check", "w3_m1r2_export_undo_gui_check")


def main():
    failed = 0
    for stem in SECTIONS:
        print("######## %s" % stem, flush=True)
        try:
            spec = importlib.util.spec_from_file_location("suite_" + stem, HERE / (stem + ".py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)  # a name that is not the stem: the section's autorun does not fire
            failed += 1 if module.main() else 0
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            print("[FAIL] %s raised" % stem, flush=True)
            failed += 1
    print("W3 M1R2 SUITE: %d section(s) failed" % failed, flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_m1r2_suite_gui_check"):
    sys.exit(main())
