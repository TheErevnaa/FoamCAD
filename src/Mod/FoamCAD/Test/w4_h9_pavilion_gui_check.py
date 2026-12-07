# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-9, BUG-1654: the feature-tree rebuild on the real model (Pavilion_Shell.FCStd), live and unprofiled.

W3 B-B measured 400 boxes (110 ms red, green) and the real model at 16.5 s before its fix but never confirmed the real
model after it. This opens a COPY of the real model once, builds the tree the GUI builds (``session(doc).feature_tree()``)
three times, and asserts the budget (250 ms, unprofiled). FOAMCAD_H9_MODEL overrides the model path. If the file is
missing the check fails (it does not skip silently): the row is then "not measured".
"""
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

OUT_DEFAULT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h9_pavilion_gui_check-w4_h9_pavilion.json")
MODEL_DEFAULT = r"N:\FoamCAD\Pavilion_Shell.FCStd"
BUDGET_MS = 250


def main():
    import FoamApp
    from PySide6 import QtWidgets

    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))
    from Gui.commands import session

    app = QtWidgets.QApplication.instance()
    passed = failed = 0
    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S")}

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    def spin(ms):
        end = time.perf_counter() + ms / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.004)

    source = os.environ.get("FOAMCAD_H9_MODEL", MODEL_DEFAULT)
    tmp = tempfile.mkdtemp(prefix="w4h9_pav_")
    try:
        check("the real model exists at %s" % source, os.path.isfile(source))
        if os.path.isfile(source):
            copy = os.path.join(tmp, "pavilion_copy.FCStd")
            shutil.copy2(source, copy)
            report["size_mb"] = round(os.path.getsize(copy) / 2 ** 20, 1)
            t0 = time.perf_counter()
            doc = FoamApp.openDocument(copy)
            report["open_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            spin(1500)
            FoamApp.setActiveDocument(doc.Name)
            facade = session(doc)
            report["objects"] = len(doc.Objects)
            times = []
            for _ in range(3):
                t0 = time.perf_counter()
                model = facade.feature_tree()
                times.append(round((time.perf_counter() - t0) * 1000, 1))
            report["feature_tree_ms"] = times
            report["nodes"] = len(model)
            as_dict = model.to_dict() if hasattr(model, "to_dict") else {}
            report["to_dict_volumes"] = sum(1 for n in as_dict.get("nodes", []) if n.get("volume_mm3"))
            print("PAVILION %s" % json.dumps(report), flush=True)
            check("the real model opened with its objects (%d)" % report["objects"], report["objects"] > 50)
            check("the feature-tree rebuild on the real model is under %d ms, every run (BUG-1654)" % BUDGET_MS,
                  max(times) < BUDGET_MS, times)
            check("to_dict() still reports volumes for the solids", report["to_dict_volumes"] > 0, report["to_dict_volumes"])
            FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the Pavilion scenario completes without exception", False)
    finally:
        out = os.environ.get("FOAMCAD_H9_OUT", OUT_DEFAULT)
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1, default=str)
        except OSError:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    print("H9 PAVILION GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w4_h9_pavilion_gui_check"):
    sys.exit(main())
