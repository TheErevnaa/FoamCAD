# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3b B-C, the latency check and the two drawing-ribbon checks
(BUG-1631), plus the ribbon check that the selection-refresh delay touches, in ONE GUI session, because GUI runs queue on GUI.lock.  A section that raises counts as a failure.
"""
import importlib.util
import runpy
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    failed = 0
    print("######## w3b_c_latency_gui_check", flush=True)
    try:
        spec = importlib.util.spec_from_file_location("suite_w3b_c_latency", HERE / "w3b_c_latency_gui_check.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        failed += 1 if module.main() else 0
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        failed += 1
    for stem in ("drawing_gui_check", "q12_assembly_drawing_gui_check", "ribbon_r5_gui_check"):
        print("######## %s" % stem, flush=True)
        try:
            runpy.run_path(str(HERE / (stem + ".py")), run_name="__main__")
        except SystemExit as exit_:
            if exit_.code not in (0, None):
                print("[FAIL] %s exited %r" % (stem, exit_.code), flush=True)
                failed += 1
        except BaseException:  # noqa: BLE001 - the section raises RuntimeError when a check failed
            traceback.print_exc()
            print("[FAIL] %s failed or raised" % stem, flush=True)
            failed += 1
    print("W3B-C SUITE: %d section(s) failed" % failed, flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3b_c_suite_gui_check"):
    sys.exit(main())
