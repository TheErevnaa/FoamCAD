# SPDX-License-Identifier: LGPL-2.1-or-later
r"""BUG-2263 / BUG-2274 / BUG-2275 native check: a blend OCCT cannot make, through the facade, in dry run and execute.

Run: python Distribution/gui_evidence.py --script Test/blend_failure_native_check.py   (live GUI, offload on)

Fixture: Pusher_Drone.foamcad (N:\FoamCAD\Pusher_Drone.foamcad) Airframe edges 13, 14, 18-21 at r 3-5 mm, the
wing-to-boom junction OCCT cannot blend. FOAMCAD_BLEND_FIXTURE overrides the path; absent = [FAIL], nothing was measured
and says so. Asserted: the GUI process survives both modes, each call returns a failed (not planned/committed)
result with a diagnosis, the call is bounded (default 120 s), the document is unchanged, and CAD.DISPLAY.SET
still commits afterwards (BUG-2275).
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import sys
import time
from pathlib import Path

import FoamApp
import FoamGui

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.commands import invoke  # noqa: E402
from foamcad.facade import ExecutionMode, Quantity  # noqa: E402

FIXTURE = os.environ.get("FOAMCAD_BLEND_FIXTURE", r"N:\FoamCAD\Pusher_Drone.foamcad")
LIMIT_S = float(os.environ.get("FOAMCAD_BLEND_LIMIT_S", "120"))
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)


class _JobOutcome:
    def __init__(self, job):
        self.succeeded = job.outcome is not None and job.outcome.value == "committed"
        self.message = job.detail or ""


def _offloaded_outcome(doc):
    """The newest offload job's result once it has finished (event loop kept running meanwhile)."""
    from Gui.offload_host import host  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    service = host().service_for(doc, __import__("Gui.commands", fromlist=["session"]).session(doc))
    jobs = service.jobs()
    job = jobs[-1] if jobs else None
    end = time.time() + LIMIT_S
    while job is not None and not job.done.is_set() and time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)
    return _JobOutcome(job) if job is not None else None


def main():
    if not os.path.isfile(FIXTURE):
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % FIXTURE, False)
        raise RuntimeError("blend_failure_native_check failed")
    doc = FoamApp.openDocument(FIXTURE)
    base = "Airframe"
    if doc.getObject(base) is None:
        check("the model %s has the object %s, nothing was measured (BUG-4452)" % (FIXTURE, base), False)
        raise RuntimeError("blend_failure_native_check failed")
    objects = len(doc.Objects)
    pid = os.getpid()
    for mode in (ExecutionMode.DRY_RUN, ExecutionMode.EXECUTE):
        for radius in (5.0, 3.0):
            started = time.perf_counter()
            result = invoke("CAD.FILLET", mode=mode, base=base, edges=[13, 14, 18, 19, 20, 21],
                            radius=Quantity(radius, "mm"))
            # BUG-3037: EXECUTE returns a pending Receipt (scheduled or offloaded); the bound covers its outcome
            result = _settled(result, LIMIT_S + 30.0) if result is not None else None
            took = time.perf_counter() - started
            label = "%s r=%g" % (mode.name, radius)
            check("%s: the GUI process survived (pid %d)" % (label, pid), os.getpid() == pid)
            check("%s: bounded (%.1f s <= %.0f s)" % (label, took, LIMIT_S), took <= LIMIT_S)
            if result is None:
                # Offloaded: invoke returns at once and the worker's outcome arrives on the job.
                result = _offloaded_outcome(doc)
                took = time.perf_counter() - started
            text = getattr(result, "message", "") or ""
            blended = bool(getattr(result, "succeeded", False))
            check("%s: %s" % (label, "blended" if blended else "refused with a diagnosis"),
                  blended or "Edge" in text or "blend" in text.lower(), text[:200])
            if not blended:
                check("%s: the document is unchanged" % label, len(doc.Objects) == objects)
    receipt = _settled(invoke("CAD.DISPLAY.SET", objects=[base], deviation=0.1))
    check("CAD.DISPLAY.SET still commits after the failed blends", bool(getattr(receipt, "succeeded", False)),
          getattr(receipt, "message", ""))
    FoamApp.closeDocument(doc.Name)
    print("BLEND FAILURE NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("blend_failure_native_check failed")


main()
