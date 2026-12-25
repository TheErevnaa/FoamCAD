# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2218: a blank worker replica of a file-backed document is built from the file plus the delta from seq 0, not from
a `saveCopy` snapshot (which blocks the owner thread for seconds on a big document). Runs under FoamCADCmd."""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig, FoamApp  # noqa: E402

work = tempfile.mkdtemp(prefix="filebase")
path = os.path.join(work, "Doc.FCStd")
seed = FoamApp.newDocument("Seed")
seed.addObject("Part::Box", "Base")
seed.recompute()
seed.saveAs(path)
FoamApp.closeDocument(seed.Name)
doc = FoamApp.openDocument(path)
rig = Rig(workers=1, doc=doc)
try:
    rig.facade.scheduler = rig.sched
    saves = []
    real = rig.executor.master.api.save_snapshot
    rig.executor.master.api.save_snapshot = lambda d, p: (saves.append(p), real(d, p))[1]
    r = rig.sched.submit(rig.box("A"))
    check(rig.pump(lambda: r.done) and r.outcome == "COMMITTED", "first task commits (%s %s)" % (r.outcome, r.detail))
    check(saves == [], "no saveCopy snapshot was taken for the first sync")
    check(rig.executor.sync_log[0][1] == "snapshot", "the first sync is a file-based snapshot: %s" % rig.executor.sync_log[:1])
    # master moves, then another task: the replica is current (delta), the object from the first task exists on both
    r2 = rig.sched.submit(rig.box("B"))
    check(rig.pump(lambda: r2.done) and r2.outcome == "COMMITTED", "second task commits (%s %s)" % (r2.outcome, r2.detail))
    check(doc.getObject("A") is not None and doc.getObject("B") is not None and doc.getObject("Base") is not None,
          "the master holds the file's object and both new boxes")
    check(rig.executor.master.file_base, "file basis was not disabled by a resync")
    # guard: the file is rewritten behind the session's back; the next blank replica must NOT be built from it
    before = len(saves)
    generation = rig.pool.slots["p0"].generation
    rig.pool.kill("p0")
    with open(path, "ab") as handle:
        handle.write(b"\x00")
    # BUG-2267: wait for the replacement itself (a killed worker that is not reaped yet still reads as ready)
    end = time.time() + 120
    while time.time() < end and not (rig.pool.slots["p0"].generation > generation and rig.pool.slots["p0"].ready):
        time.sleep(0.02)
    check(rig.pool.slots["p0"].generation > generation and rig.pool.wait_ready(120), "the killed worker was replaced")
    r3 = rig.sched.submit(rig.box("C"))
    check(rig.pump(lambda: r3.done) and r3.outcome == "COMMITTED", "third task commits (%s %s)" % (r3.outcome, r3.detail))
    check(len(saves) == before + 1, "a changed file falls back to a saveCopy snapshot (%d -> %d)" % (before, len(saves)))
    check(not (rig.executor.master.file_base and rig.executor.master._base_file()), "the changed file is no base any more")
    check(doc.getObject("C") is not None, "the fallback replica produced a usable result")
finally:
    rig.close()
finish("sched_filebase_check")
