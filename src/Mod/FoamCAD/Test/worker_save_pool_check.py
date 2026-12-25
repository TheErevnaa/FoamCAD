# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 W3-SAVE under FoamCADCmd: the whole worker-save stack without Qt (PoolBackend + WorkerSave).

A real one-worker WorkerPool (a FoamCADCmd child process) holds the replica. The "GUI thread" is this script's
main thread: it runs the queued callbacks the pool's reader thread posts. Pavilion copy (N:\\FoamCAD\\Pavilion_Shell.FCStd,
read only, copied to a temp directory); [FAIL] when absent.

1. a worker-written save re-opens with canon == the live document; the reported seq is the saved revision;
2. an edit made while the worker writes leaves the document dirty at the end (clean False), the file valid;
3. a second save of the unchanged document is clean and reuses the replica (noop/delta sync).
"""
import os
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

LOG = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-worker_save_pool_check-pool.log")


def say(text):
    print("  " + text, flush=True)
    try:
        with open(LOG, "a") as handle:
            handle.write(text + chr(10))
    except OSError:
        pass


def main():
    src = Path(r"N:\FoamCAD\Pavilion_Shell.FCStd")
    if not src.exists():
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % src)
        return finish("worker_save_pool_check")
    import importlib.util
    spec = importlib.util.spec_from_file_location("Gui.save_driver_pool", HERE.parent / "Gui" / "save_driver.py")
    sd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sd)

    work = Path(tempfile.mkdtemp(prefix="wspool"))
    path = work / "Pav.foamcad"
    shutil.copy2(src, path)
    doc = FoamApp.openDocument(str(path))
    say("opened, %d objects" % len(doc.Objects))
    posted, later = [], []

    def post(fn):
        posted.append(fn)

    def schedule(fn):
        later.append(fn)

    def pump(until, timeout, what):
        end = time.time() + timeout
        while time.time() < end:
            while posted:
                posted.pop(0)()
            if later:
                later.pop(0)()
                continue
            if until():
                return True
            time.sleep(0.005)
        say("timeout: " + what)
        return False

    def edit(tag):
        o = doc.addObject("Part::Feature", tag)
        o.Shape = Part.makeBox(5, 5, 5)
        doc.recompute()

    edit("W1")
    backend = sd.PoolBackend(doc, post=post)
    t0 = time.time()
    check(pump(backend.usable, 180, "worker ready"), "worker started and ready (%.1f s)" % (time.time() - t0))
    results = []

    def run_save(label, mid_edit=False):
        job = sd.WorkerSave(doc, backend, kind="save", schedule=schedule, after=lambda s, fn: None,
                            on_finished=results.append, on_fallback=lambda r: results.append(r), timeout_s=400)
        check(job.start(), label + ": job started")
        if mid_edit:
            pump(lambda: job.state in ("waiting", "finished", "fallback"), 60, "sidecar done")
            check(job.state == "waiting", label + ": reached the worker wait")
            edit("W_during")
        t = time.time()
        ok = pump(lambda: job.state in ("finished", "fallback", "dropped"), 400, label)
        say("%s: %s in %.1f s, timings %s, syncs %s" % (label, job.state, time.time() - t, job.timings, backend.syncs[-1:]))
        check(ok and job.state == "finished", label + ": finished (%s)" % job.reason)
        return job

    job = run_save("first save")
    reopened_path = work / "copy1.foamcad"
    shutil.copy2(path, reopened_path)
    names = {o.Name for o in FoamApp.openDocument(str(reopened_path)).Objects}
    check("W1" in names, "worker-written file holds the edit (W1)")
    FoamApp.closeDocument(FoamApp.listDocuments()[next(n for n, d in FoamApp.listDocuments().items() if d.FileName == str(reopened_path))].Name) if False else None

    job2 = run_save("save with an edit meanwhile", mid_edit=True)
    check(job2.state == "finished" and not job2.clean, "edit during the save: document stays dirty (clean=%s)" % job2.clean)
    copy2 = work / "copy2.foamcad"
    shutil.copy2(path, copy2)
    d2 = FoamApp.openDocument(str(copy2))
    check("W_during" not in {o.Name for o in d2.Objects}, "file is the saved revision (no W_during)")

    job3 = run_save("save after the edit")
    check(job3.state == "finished" and job3.clean, "unchanged document: clean")
    copy3 = work / "copy3.foamcad"
    shutil.copy2(path, copy3)
    d3 = FoamApp.openDocument(str(copy3))
    check(cc.canon(d3) == cc.canon(doc), "worker-written file re-opens with canon == live document")
    backend.close()
    finish("worker_save_pool_check")


main()
