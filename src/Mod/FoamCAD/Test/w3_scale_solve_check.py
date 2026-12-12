# SPDX-License-Identifier: LGPL-2.1-or-later
"""W3 N9-21: CAD.ASSEMBLY.SOLVE on a saved Q20 fixture must succeed, or say why it did not.

q20_scale_check's 10,000-occurrence exact worker saw SOLVE end ROLLED_BACK while the lightweight file of the
same assembly solved (COMMITTED). This opens the saved fixture of ``W3S_SOLVE_SIZE`` (default 10000) in
``W3S_SOLVE_MODE`` (default exact), solves twice and prints the facade status and message of each, so a
failure carries its reason. W3S_SOLVE_TOUCH=1 touches and recomputes every link first, as the worker does; W3S_OUT is a folder for
w3_scale_solve_probe.log (the full messages). The fixture comes from FOAMCAD_Q20_DIR (Test/q20_scale_check.py); a
missing one is written first by a child FoamCADCmd, so a clean machine runs the solve too.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

import q20_scale_fixture as fixture  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main() -> int:
    total = int(os.environ.get("W3S_SOLVE_SIZE", "10000"))
    mode = os.environ.get("W3S_SOLVE_MODE", "exact")
    path = fixture.fixture_path(total, mode)
    why = "" if path.is_file() else fixture.write_in_child(total, path)
    check("fixture %s exists %s" % (path.name, why), path.is_file())
    if not path.is_file():
        print("W3 SCALE SOLVE: %d pass, %d fail" % (passed, failed))
        return 1
    doc = FoamApp.openDocument(str(path))
    try:
        run = fixture.session(doc)
        assembly = doc.getObject("Assembly")
        if os.environ.get("W3S_SOLVE_TOUCH") == "1":  # what q20_scale_worker does before its solve
            for link in assembly.Group:
                link.touch()
            assembly.touch()
            doc.recompute()
        for attempt in (1, 2):
            started = time.perf_counter()
            result = run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=assembly.Name)
            elapsed = time.perf_counter() - started
            print("[INFO] solve %d: %s in %.1f s: %s" % (
                attempt, result.status.value if hasattr(result.status, "value") else result.status,
                elapsed, (result.message or "")[:600]), flush=True)
            if os.environ.get("W3S_OUT"):
                with open(os.path.join(os.environ["W3S_OUT"], "w3_scale_solve_probe.log"), "a",
                          encoding="utf-8") as handle:
                    handle.write("%d %s touch=%s attempt %d: %s %.1fs %s\n" % (
                        total, mode, os.environ.get("W3S_SOLVE_TOUCH", "0"), attempt,
                        getattr(result.status, "value", result.status), elapsed, result.message))
            check("%d %s: solve %d succeeds (%s)" % (total, mode, attempt, (result.message or "")[:160]),
                  result.succeeded)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("W3 SCALE SOLVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
