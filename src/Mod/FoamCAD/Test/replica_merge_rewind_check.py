# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2197 native check: a task merged after the master moved on re-syncs its replica by delta, not snapshot.

`ReplicaMaster.merge_task_result` used to set `acked_seq = None` whenever a commit came between the task's base and
its merge, so the next sync of that replica was a full `saveCopy` snapshot. `settle_message` now rewinds the replica
to the task's base and sends the master's change set from there. Real FoamApp documents, `FoamAppApi`, an in-process
replica (LoopbackTransport).

Run: FoamCADCmd.exe Test/replica_merge_rewind_check.py      (foamcad from src)
Expected: "[PASS] no snapshot after the merge ...", "[PASS] next sync is a noop ...", "[PASS] replica content equals
the master's ...", "RESULT: PASS". `FOAMCAD_2197_BEFORE=1` restores the old settle (None: re-snapshot) as the
negative control and must FAIL the first two lines.
"""
import os
import sys
import tempfile

SRC = r"N:\FoamCAD\foamcad-src\src\Mod\FoamCAD"
sys.path.insert(0, SRC)
for name in tuple(sys.modules):
    if name == "foamcad" or name.startswith("foamcad."):
        del sys.modules[name]

import FoamApp  # noqa: E402
import Part  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.replica.master import LoopbackTransport, ReplicaMaster  # noqa: E402
from foamcad.replica.worker import ReplicaWorker  # noqa: E402

V = FoamApp.Vector


def placements(doc):
    return {o.Name: (tuple(o.Placement.Base), tuple(o.Placement.Rotation.Q)) for o in doc.Objects}


def main():
    fails = []

    def check(ok, what):
        print(("  [PASS] " if ok else "  [FAIL] ") + what, flush=True)
        if not ok:
            fails.append(what)

    doc = FoamApp.newDocument("M2197")
    for i in range(6):
        doc.addObject("Part::Feature", "B%d" % i).Shape = Part.makeBox(10 + i, 10, 10)
    doc.recompute()
    api = FoamAppApi(FoamApp)
    master = ReplicaMaster(doc, api, snapshot_dir=tempfile.mkdtemp(prefix="foamcad-2197-"))
    if os.environ.get("FOAMCAD_2197_BEFORE"):
        master.settle_message = lambda *args, **kwargs: None  # the old merge: the replica is re-snapshotted
    worker = ReplicaWorker(api)
    first = master.attach("r1", LoopbackTransport(worker))
    check(first.kind == "snapshot", "attach is a snapshot (%s)" % first.kind)

    def work(replica):  # the task: move B0 on the replica
        replica.getObject("B0").Placement = FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation())
        replica.recompute()

    result = worker.run_task(work)[0]
    doc.getObject("B3").Placement = FoamApp.Placement(V(0, 50, 0), FoamApp.Rotation())  # a commit the task did not see
    doc.recompute()
    snapshots = sum(1 for e in master.events if e.get("kind") == "snapshot")
    master.merge_task_result("r1", result, transaction_label="merge 2197")
    after = sum(1 for e in master.events if e.get("kind") == "snapshot")
    check(after == snapshots and master.acked_seq("r1") == api.seq(doc),
          "no snapshot after the merge; replica acked at the master's seq (%s == %s)"
          % (master.acked_seq("r1"), api.seq(doc)))
    nxt = master.sync("r1")[0]
    check(nxt.kind == "noop", "next sync is a noop, not a snapshot (%s)" % nxt.kind)
    check(placements(worker.doc) == placements(doc), "replica content equals the master's (placements of 6 bodies)")
    check(doc.getObject("B0").Placement.Base.x == 100 and doc.getObject("B3").Placement.Base.y == 50,
          "master holds the task's move and its own commit")
    print("RESULT: %s" % ("PASS" if not fails else "FAIL (%d)" % len(fails)), flush=True)
    return 1 if fails else 0


if __name__ in ("__main__", "replica_merge_rewind_check"):
    code = main()
    if __name__ == "__main__":
        sys.exit(code)
