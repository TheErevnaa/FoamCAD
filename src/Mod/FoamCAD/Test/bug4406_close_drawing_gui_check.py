# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4406: closing A1_alt (an assembly with a TechDraw page and its four part documents) blocked the GUI thread.

Run with ``Distribution/gui_evidence.py --script Test/bug4406_close_drawing_gui_check.py``; the session record is
the result. The fixture is copied afresh for each round (``BUG4406_FIXTURE``: plan-026 sessions/w4-draft-b,
A1_alt.foamcad with its part files).

Cause: A1_alt's drawing views start their hidden-line runs (HLR, a QtConcurrent thread) when the file opens. A view
deleted while its run was still going waited for it in its destructor, on the GUI thread: 2.5-5 s for A1_alt.

1. Three rounds: open A1_alt, wait 2.5 s (the views' HLR still runs), close it. Each close must take under 0.5 s,
   leave the four part documents open (as before) and close them normally afterwards.
2. Behaviour: open once more and wait; every drawing view gets its visible lines, as before the change.
3. A view's HLR started by a recompute (Touched + recompute) and its document closed straight away: no crash, the
   next open works (the run finishes in the pool; the application waits for leftovers only when it quits).
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import check, finish, note, settle  # noqa: E402

import FoamApp  # noqa: E402

FIXTURE = Path(os.environ.get("BUG4406_FIXTURE")
               or r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w4-draft-b")
PARTS = ["M5", "M6_bracket", "M7", "M9_hinge_final"]
LIMIT_S = 0.5


def fresh_copy():
    target = Path(tempfile.mkdtemp(prefix="bug4406_"))
    for item in FIXTURE.glob("*.foamcad"):
        shutil.copy2(item, target / item.name)
    return target / "A1_alt.foamcad"


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(200)


def views(doc):
    return [o for o in doc.Objects if o.isDerivedFrom("TechDraw::DrawViewPart")]


def open_a1():
    started = time.perf_counter()
    doc = FoamApp.openDocument(str(fresh_copy()))
    note("open: %.2f s, documents %s" % (time.perf_counter() - started, sorted(FoamApp.listDocuments())))
    return doc


def timed_close(name):
    started = time.perf_counter()
    FoamApp.closeDocument(name)
    return time.perf_counter() - started


def main():
    close_all()
    for round_no in (1, 2, 3):
        doc = open_a1()
        check(views(doc), "round %d: A1_alt has drawing views (%d)" % (round_no, len(views(doc))))
        settle(2500)
        took = timed_close("A1_alt")
        left = sorted(FoamApp.listDocuments())
        note("round %d: close A1_alt %.3f s; left %s" % (round_no, took, left))
        check(took < LIMIT_S, "round %d: closing A1_alt blocks the GUI thread %.3f s (< %.1f s)"
              % (round_no, took, LIMIT_S))
        check(left == PARTS, "round %d: the part documents stay open as before (%s)" % (round_no, left))
        part_times = [timed_close(name) for name in left]
        check(not FoamApp.listDocuments(), "round %d: the part documents close (%s s)"
              % (round_no, ", ".join("%.3f" % t for t in part_times)))
        settle(300)

    doc = open_a1()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if all(len(v.getVisibleEdges()) > 0 for v in views(doc)):
            break
        settle(250)
    counts = {v.Name: len(v.getVisibleEdges()) for v in views(doc)}
    note("visible edges per view: %s" % counts)
    check(counts and all(counts.values()), "every drawing view gets its visible lines")

    view = views(doc)[0]
    view.touch()
    doc.recompute()
    took = timed_close("A1_alt")
    check(took < LIMIT_S, "close right after a view's recompute started its HLR: %.3f s" % took)
    close_all()
    doc = open_a1()
    check(doc is not None and views(doc), "A1_alt opens again after the leftover HLR run")
    settle(500)
    close_all()


try:
    main()
finally:
    close_all()
    finish("BUG4406_CLOSE_DRAWING")
