# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: profile opening a large-assembly fixture in the live GUI (BUG-750).

Env: Q20P_FILE (fixture path), Q20P_OUT (folder for profile text), Q20P_SETTLE (seconds of event loop to
profile after openDocument returns, default 20), Q20P_NOPROFILE=1 (time only, no cProfile overhead).
Records: openDocument wall time, event-loop settle time, top cumulative/tottime Python functions.
"""
import cProfile
import io
import os
import tempfile
import pstats
import sys
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    path = os.environ.get("Q20P_FILE")
    if not path:  # BUG-3042: self-contained; without a named file it profiles the 1000-occurrence fixture
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import q20_scale_fixture as q20

        fixture = q20.fixture_path(1000, "exact")
        if not fixture.is_file():
            q20.write_fixtures(1000, fixture.parent)
        path = str(fixture)
    out = Path(os.environ.get("Q20P_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q20_open_profile_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    settle_s = float(os.environ.get("Q20P_SETTLE", "20"))
    app = QtWidgets.QApplication.instance()
    prof = None if os.environ.get("Q20P_NOPROFILE") == "1" else cProfile.Profile()
    t0 = time.perf_counter()
    if prof:
        prof.enable()
    doc = FoamApp.openDocument(path)
    t_open = time.perf_counter() - t0
    FoamApp.setActiveDocument(doc.Name)
    t1 = time.perf_counter()
    end = t1 + settle_s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)
    if prof:
        prof.disable()
    t_settle = time.perf_counter() - t1
    tag = Path(path).stem + ("_noprof" if prof is None else "")
    lines = ["openDocument %.2f s; event loop %.2f s; objects %d" % (t_open, t_settle, len(doc.Objects))]
    if prof:
        for key in ("cumulative", "tottime"):
            buf = io.StringIO()
            pstats.Stats(prof, stream=buf).sort_stats(key).print_stats(45)
            lines.append("=== sorted by " + key + "\n" + buf.getvalue())
    (out / ("open_profile_%s.txt" % tag)).write_text("\n".join(lines), encoding="utf-8")
    print(lines[0], flush=True)
    FoamApp.closeDocument(doc.Name)
    limit = float(os.environ.get("Q20P_MAX_OPEN_S", "120"))
    ok = t_open <= limit
    print("[%s] %s opens in %.1f s (limit %.0f s)" % ("PASS" if ok else "FAIL", Path(path).name, t_open, limit), flush=True)
    print("Q20 OPEN PROFILE: %d pass, %d fail" % (int(ok), int(not ok)), flush=True)
    return 0


if __name__ in ("__main__", "q20_open_profile_gui_check"):
    sys.exit(main())
