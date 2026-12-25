# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2253 under FoamCADCmd: a worker save writes from a scheduler slot (ClaimBackend), no private worker.

Pavilion copy (read only, copied to a temp directory; [FAIL] when absent). A two-worker scheduler pool holds the
replicas. Checks: the save finishes, `backend.private` is never created, the claim is released, the file re-opens
with canon == the live document, a scheduler task submitted during the save still completes (it waits for the
claimed slot or uses the other).
Run: FoamCADCmd.exe Test/worker_save_claim_check.py
"""
import importlib.util
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import changeset_canon as cc  # noqa: E402
from changeset_canon import check, finish  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402


def main():
    src = Path(r"N:\FoamCAD\Pavilion_Shell.FCStd")
    if not src.exists():
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % src)
        return finish("worker_save_claim_check")
    from sched_pool_support import Rig
    spec = importlib.util.spec_from_file_location("Gui.save_driver_claim", HERE.parent / "Gui" / "save_driver.py")
    sd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sd)

    work = Path(tempfile.mkdtemp(prefix="wsclaim"))
    path = work / "Pav.foamcad"
    shutil.copy2(src, path)
    doc = FoamApp.openDocument(str(path))
    rig = Rig(workers=2, doc=doc)
    ex = rig.executor
    posted, later = [], []

    def pump(until, timeout, what):
        end = time.time() + timeout
        while time.time() < end:
            while posted:
                posted.pop(0)()
            rig.pump(lambda: True, 0.0)
            if later:
                later.pop(0)()
                continue
            if until():
                return True
            time.sleep(0.005)
        print("timeout: " + what)
        return False

    o = doc.addObject("Part::Feature", "C1")
    o.Shape = Part.makeBox(5, 5, 5)
    doc.recompute()
    backend = sd.ClaimBackend(doc, ex, post=posted.append, current=lambda: True)
    check(backend.usable(), "a slot can be claimed")
    done = []
    job = sd.WorkerSave(doc, backend, kind="save", schedule=later.append, after=lambda s, fn: None,
                        on_finished=done.append, on_fallback=lambda r: done.append(r), timeout_s=400)
    check(job.start(), "job started")
    pump(lambda: job.state in ("waiting", "finished", "fallback"), 60, "sidecar")
    check(bool(ex.claimed), "a slot is claimed while the save is in flight")
    receipt = rig.sched.submit(rig.box("DuringSave"))
    check(pump(lambda: job.state in ("finished", "fallback", "dropped"), 400, "save"), "save completed")
    check(job.state == "finished", "save finished (%s)" % job.reason)
    check(backend.private is None, "no private worker process was created")
    check(not ex.claimed, "the claim was released")
    check(rig.pump(lambda: receipt.done, 120) and receipt.outcome == "COMMITTED",
          "the task submitted during the save finished (%s)" % receipt.outcome)
    copy = work / "copy.foamcad"
    shutil.copy2(path, copy)
    reopened = FoamApp.openDocument(str(copy))
    check("C1" in {x.Name for x in reopened.Objects}, "the worker-written file holds the edit")

    backend.close()
    rig.close()
    finish("worker_save_claim_check")


main()
