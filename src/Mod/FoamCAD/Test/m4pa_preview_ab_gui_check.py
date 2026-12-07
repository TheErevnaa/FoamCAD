# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: M4P-A diagnostic A/B of the light-preview budget in ONE session.

Runs Test/w3_budget_gui_check.py (phase ``preview`` only, the M4 recorder's own measurement code) several times:
the burst window forced to the old 150 ms (``options_host._CHEAP_BURST_MS = 150``) and the shipped value. Same
process, same load, alternating, so the comparison does not depend on what else runs on the machine.

Env: M4PA_OUT (folder), M4PA_ORDER (comma list of burst ms, default "150,shipped,shipped,150,shipped").
Records one budget-record-<tag>.json per run (``preview.light.p95``) and prints the verdicts. The check itself
fails only when a run could not measure.
"""
import os
import tempfile
import sys
import time
from pathlib import Path


def main():
    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test"), str(module / "Distribution")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import importlib.util
    spec = importlib.util.spec_from_file_location("w3_lib", str(module / "Test" / "w3_budget_gui_check.py"))
    w3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w3)  # a different module name: the file runs main() on import under its own name
    from Gui import options_host

    out = os.environ.get("M4PA_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4pa_preview_ab_gui_check"))
    shipped = options_host._CHEAP_BURST_MS
    order = [s for s in os.environ.get("M4PA_ORDER", "150,shipped,shipped,150,shipped").split(",") if s]
    os.environ["FOAMCAD_W3B_OUT"] = out
    os.environ["FOAMCAD_W3B_ONLY"] = "preview"
    os.environ.setdefault("FOAMCAD_W3B_PREVIEWS", "12")
    failed = 0
    for index, item in enumerate(order):
        options_host._CHEAP_BURST_MS = shipped if item == "shipped" else int(item)
        os.environ["FOAMCAD_W3B_TAG"] = "run%d-burst%d" % (index, options_host._CHEAP_BURST_MS)
        print("[INFO] M4PA run %d burst=%d ms" % (index, options_host._CHEAP_BURST_MS), flush=True)
        failed += int(w3.main() != 0)
    options_host._CHEAP_BURST_MS = shipped
    if os.environ.get("M4PA_PROFILE_PREVIEW"):
        import cProfile
        import io
        import pstats

        os.environ["FOAMCAD_W3B_TAG"] = "profiled"
        profiler = cProfile.Profile()
        profiler.enable()
        w3.main()
        profiler.disable()
        profiler.dump_stats(str(Path(out, "preview.prof")))
        for key in ("cumulative", "tottime"):
            buf = io.StringIO()
            pstats.Stats(profiler, stream=buf).sort_stats(key).print_stats(60)
            Path(out, "preview_profile_%s.txt" % key).write_text(buf.getvalue(), encoding="utf-8")
            print("=== preview profile by " + key + chr(10) + buf.getvalue()[:9000], flush=True)
    print("M4PA PREVIEW AB: %d pass, %d fail" % (len(order) - failed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "m4pa_preview_ab_gui_check"):
    sys.exit(main())
