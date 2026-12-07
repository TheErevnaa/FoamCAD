# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 W3-SAVE under FoamCADCmd: saveCopy writes the exact path (BUG-2220) and the replica save task.

1. ``Document.saveCopy(path)`` writes exactly ``path`` for any extension (and none).
2. ``replica.save_task.run_save`` on a replica document: the worker-written archive re-opens with a canon equal
   to the replica's, carries the master's document-level header, and has the sidecar entries appended.
3. A replica that is not at the requested revision writes nothing.
"""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import changeset_canon as cc  # noqa: E402
from changeset_canon import check, finish  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402
from foamcad.replica import header as hdr, save_task  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.replica.messages import SaveRequest  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="worksave"))


def build(name):
    d = FoamApp.newDocument(name)
    for i in range(6):
        o = d.addObject("Part::Feature", "B%d" % i)
        o.Shape = Part.makeBox(10 + i, 10, 10)
    d.recompute()
    return d


def main():
    master = build("Master")
    master.Comment = "Master comment"
    master.addProperty("App::PropertyString", "FoamCADWorkflow", "FoamCAD")
    master.FoamCADWorkflow = "W" * 5000

    print("== saveCopy writes the exact path", flush=True)
    for leaf in ("exact.bin", "noext", "x.foamcad", "y.FCStd.part"):
        target = OUT / leaf
        master.saveCopy(str(target))
        check(target.is_file(), "saveCopy(%s) wrote that path" % leaf)
        check(not (OUT / (leaf + ".foamcad")).exists() or leaf.endswith(".foamcad"),
              "saveCopy(%s) added no extension" % leaf)
        check(zipfile.is_zipfile(target), "%s is a valid archive" % leaf)

    print("== worker-written save", flush=True)
    api = FoamAppApi(FoamApp)
    snap = OUT / "replica_base.foamcad"
    master.saveCopy(str(snap))
    replica = FoamApp.openDocument(str(snap))
    canon_replica = cc.canon(replica)
    side = OUT / "side.zip"
    with zipfile.ZipFile(side, "w") as z:
        z.writestr("GuiDocument.xml", "<Document SchemaVersion='1'/>")
    collected = hdr.collect(master)
    sent = hdr.Sent()
    out = OUT / "worker_out.foamcad"
    req = SaveRequest("t1", api.doc_uuid(replica), api.seq(replica), str(out), sent.message(collected), str(side))
    rep = save_task.run_save(api, replica, req, {})
    check(rep.status == "done", "run_save done (%s %s)" % (rep.status, rep.detail))
    check(out.is_file() and rep.size == out.stat().st_size, "archive exists with the reported size")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        check(names[-1] == "GuiDocument.xml" and names.count("GuiDocument.xml") == 1,
              "GUI sidecar entry appended last (%s)" % names[-3:])
        check(z.testzip() is None, "archive CRC ok")
    reopened = FoamApp.openDocument(str(out))
    check(cc.canon(reopened) == canon_replica, "re-opened worker file has the replica's canon")
    check(reopened.Comment == "Master comment", "document Comment comes from the master header (%r)" % reopened.Comment)
    check(getattr(reopened, "FoamCADWorkflow", None) == "W" * 5000, "FoamCADWorkflow carried by the header")

    print("== wrong revision", flush=True)
    stale = SaveRequest("t2", api.doc_uuid(replica), api.seq(replica) + 5, str(OUT / "never.foamcad"), {}, "")
    rep2 = save_task.run_save(api, replica, stale, {})
    check(rep2.status == "resync" and not (OUT / "never.foamcad").exists(), "stale revision: resync, nothing written")

    finish("worker_save_check")


main()
