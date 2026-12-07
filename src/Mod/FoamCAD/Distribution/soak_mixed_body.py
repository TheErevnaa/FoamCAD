# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T10 soak body: mixed parallel operations for N hours, with drift / memory / leak checks at the end.

Not started by hand: `Distribution/soak_mixed.py` runs it (headless under FoamCADCmd, or inside the GUI through
gui_evidence.py) and sets the environment:

    SOAK_SECONDS   how long to keep the mixed load going (default 120)
    SOAK_OUT       JSON result file
    SOAK_SAMPLE_S  seconds between samples of private bytes / worker processes / staging folders (default 30)
    SOAK_HOLES     size of the heavy fixture (default 12: a cut of ~0.3 s)
    SOAK_DOC_OPS   operations per document before it is closed and a new one opened (default 60)
    SOAK_SEED      random seed (default 1)
    SOAK_TEMP      the soak's private temp folder (set as TEMP/TMP by the runner): staging folders are counted there
    SOAK_MEM_LIMIT_MB   allowed private-bytes growth of this process after warm-up (default 50)

Each round submits 3-6 operations at once, drawn from: a trivial create, a heavy Boolean cut, a heavy cut that is
cancelled 0.1-0.4 s in, a heavy cut whose worker is killed (the crash retry), and a repeat of an earlier result's
undo-free neighbour (a second cut on the same operands). Documents are recycled every SOAK_DOC_OPS operations (a
new document, a new pool), which exercises the open/close path the leaks hide in.

Pass criteria, printed as [PASS]/[FAIL]: no replica drift (before each document closes, every worker that the
master believes in sync is asked for its digest after one final op per worker, and must equal the master's), private
bytes of this process grew less than SOAK_MEM_LIMIT_MB from the end of the first two documents to the end, no
FoamCADCmd/worker process of this one alive after the last pool closed, no staging folder left in SOAK_TEMP, and no
operation ended in an outcome the mix does not expect (crashed / failed / refused / stale).
"""
import json
import os
import random
import shutil
import sys
import time
from pathlib import Path

import FoamApp

from qual_common import (Report, add_heavy, descendants, private_bytes)

SECONDS = float(os.environ.get("SOAK_SECONDS", "120"))
SAMPLE_S = float(os.environ.get("SOAK_SAMPLE_S", "30"))
HOLES = int(os.environ.get("SOAK_HOLES", "12"))
DOC_OPS = int(os.environ.get("SOAK_DOC_OPS", "60"))
STRICT_MAPS = os.environ.get("SOAK_STRICT_MAPS", "") not in ("", "0")   # element-map-only differences fail too
MEM_LIMIT = int(os.environ.get("SOAK_MEM_LIMIT_MB", "50")) * 1024 * 1024
TEMP = os.environ.get("SOAK_TEMP") or os.environ.get("TEMP", "")
GUI = bool(getattr(FoamApp, "GuiUp", False))
rng = random.Random(int(os.environ.get("SOAK_SEED", "1")))
report = Report("soak_mixed")
if GUI:
    os.environ["FOAMCAD_EXECUTION"] = "scheduled"
    os.environ["FOAMCAD_OFFLOAD"] = "0"   # route heavy Booleans through the P3 scheduler, not the older per-job offload
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance()
#: application scratch (`FoamCAD`), the evidence runner's session folder (`foamcad-gui-*`) and its stall monitor files
HARNESS_OWNED = ("FoamCAD", "foamcad-gui-", "foamcad-stall-")
EXPECTED = {"COMMITTED", "cancelled"}   # 'crashed' is tolerated only in a batch where a worker was cancelled / killed


def pump(until, limit=300.0):
    end = time.time() + limit
    while time.time() < end and not until():
        if GUI:
            app.processEvents()
        elif rig is not None:
            rig.pump(lambda: True, 0)   # drain the owner queue
        time.sleep(0.002)
    return until()


def staging():
    """Folders and files directly under the soak's private temp folder (the application's own `FoamCAD` scratch
    folder, which holds its cache, is not a staging folder)."""
    try:
        return sorted(p.name for p in Path(TEMP).iterdir() if not p.name.startswith(HARNESS_OWNED)) if TEMP and Path(TEMP).is_dir() else []
    except OSError:
        return []


class _Done:
    """A finished receipt for an operation `invoke` ran inline (instant class)."""
    done, state, detail = True, "done", ""

    def __init__(self, result):
        self.outcome = "COMMITTED" if getattr(result, "succeeded", False) else "failed"
        if self.outcome != "COMMITTED":
            self.detail = repr(result)

    def cancel(self):
        pass


class Session:
    """One document with its scheduler and pool, in the GUI path (invoke + job_host) or the headless one (Rig)."""

    def __init__(self, index):
        self.index = index
        self.ops = 0
        self.fixtures = []
        if GUI:
            os.environ["FOAMCAD_EXECUTION"] = "scheduled"
            import FoamGui
            from Gui.commands import session
            from Gui import job_host
            self.doc = FoamApp.newDocument("Soak%d" % index)
            self.name = self.doc.Name
            self.doc.UndoMode = 1
            FoamApp.setActiveDocument(self.doc.Name)
            FoamGui.setActiveDocument(self.doc.Name)
            self.facade = session(self.doc)
            self.host = job_host
            self.entry = None
        else:
            from sched_pool_support import Rig
            self.rig = Rig(workers=int(os.environ.get("SOAK_WORKERS", "3")))
            self.doc, self.facade = self.rig.doc, self.rig.facade
        for k in range(4):
            self.fixtures.append(add_heavy(self.doc, str(k), HOLES))

    # -- plumbing the two paths differ in ---------------------------------------------------------------------
    def submit(self, op, **params):
        self.ops += 1
        if GUI:
            from Gui.commands import invoke
            from foamcad.facade.envelope import Quantity
            if op == "box":
                receipt = invoke("CAD.PRIMITIVE.CREATE", then=lambda r: None, kind="box", name=params["name"],
                                 length=Quantity(20.0, "mm"), width=Quantity(10.0, "mm"), height=Quantity(5.0, "mm"))
            else:
                receipt = invoke("CAD.BOOLEAN.CUT", then=lambda r: None, base=params["base"], tool=params["tool"],
                                 name=params["name"])
            if self.entry is None:
                self.entry = self.host.host().entries.get(self.doc.Name)
            if not hasattr(receipt, "done"):   # an instant op returns its CommandResult (or None) at once
                receipt = _Done(receipt)
            return receipt
        if op == "box":
            return self.rig.sched.submit(self.rig.box(params["name"]))
        return self.rig.sched.submit(self.rig.cmd("CAD.BOOLEAN.CUT", base=params["base"], tool=params["tool"],
                                                  name=params["name"]))

    @property
    def pool(self):
        return (self.entry.pool if self.entry else None) if GUI else self.rig.pool

    @property
    def master(self):
        sched = self.entry.scheduler if (GUI and self.entry) else (None if GUI else self.rig.sched)
        return sched.executor.master if sched is not None else None

    def close(self):
        if GUI:
            FoamApp.closeDocument(self.name)
            pump(lambda: self.name not in FoamApp.listDocuments(), 30)
        else:
            self.rig.close()
            FoamApp.closeDocument(self.doc.Name)
            shutil.rmtree(str(self.rig.pool.root), ignore_errors=True)   # the Rig's own folder, not the product's
        pump(lambda: False, 0.2)


def drift_probe(s):
    """For every worker the master believes holds a replica: bring it to the master's latest state with the real delta,
    ask it to save its document (`SaveRequest`, the same path the Save command uses), reopen that file here and compare
    every object's digest with the master's. Any object that differs is drift. (The workers do not verify digests on
    their hot path, and their live digest differs from the master's after a Boolean even though the saved documents are
    identical - see REPORT - so the saved document is the comparison.)"""
    import tempfile
    from foamcad.replica import digest
    from foamcad.replica.changeset_api import FoamAppApi
    from foamcad.replica.messages import ResyncRequest, SaveRequest

    if s.pool is None or s.master is None:
        return {"skipped": "no pool yet"}
    pump(lambda: False, 0.3)
    api = FoamAppApi(FoamApp)
    master = s.master
    verdict, counts = {}, {}
    folder = tempfile.mkdtemp(prefix="soakdrift")
    try:
        for name, rs in list(master.replicas.items()):
            slot = s.pool.slots[name]
            if rs.acked_seq is None or not slot.ready or not slot.alive:
                verdict[name] = "not-compared (replica has no state: replaced or not yet synced)"
                continue
            plan = master.plan_sync(name)
            if plan.kind == "snapshot":
                master.note_ack(name, plan, None)   # drops the snapshot file; a snapshot is a rebuild, not a comparison
                verdict[name] = "not-compared (the master would need a snapshot)"
                continue
            seq = master.seq()
            got = {}
            for msg in plan.messages:
                s.pool.send(name, msg, lambda reply, got=got: got.__setitem__("delta", reply))
            path = os.path.join(folder, "%s.FCStd" % name)
            s.pool.send(name, SaveRequest("soak-%s" % name, api.doc_uuid(s.doc), seq, path),
                        lambda reply, got=got: got.__setitem__("save", reply))
            pump(lambda: "save" in got, 120)
            delta, saved = got.get("delta"), got.get("save")
            if plan.messages and isinstance(delta, ResyncRequest):
                verdict[name] = "RESYNC-AFTER-DELTA (%s %s)" % (delta.reason, delta.detail)
                master.replicas[name].acked_seq = None
                continue
            master.replicas[name].acked_seq = seq
            if saved is None or getattr(saved, "status", "") != "done":
                verdict[name] = "not-compared (save %s %s)" % (getattr(saved, "status", "no reply"), getattr(saved, "detail", ""))
                continue
            # the master's own saved-and-reopened copy, so both sides went through the same file round trip
            master_path = os.path.join(folder, "master-%s.FCStd" % name)
            s.doc.saveCopy(master_path)
            master_copy = FoamApp.openDocument(master_path)
            master_digests = digest.document_digests(master_copy)
            master_objects = {o.ID: o for o in master_copy.Objects}
            reopened = FoamApp.openDocument(path)
            try:
                differing = digest.differing(master_digests, digest.document_digests(reopened))
                detail, geometry, maps_only = [], [], []
                for oid in differing:
                    mo = master_objects.get(oid)
                    ro = next((o for o in reopened.Objects if o.ID == oid), None)
                    if mo is None or ro is None:
                        geometry.append(oid)
                        detail.append("%s only on the %s" % (oid, "replica" if mo is None else "master"))
                        continue
                    props = [q for q in sorted(set(mo.PropertiesList) & set(ro.PropertiesList))
                             if q not in digest.IGNORED_PROPERTIES and digest.property_digest(mo, q) != digest.property_digest(ro, q)]
                    if props and set(props) <= {"Visibility"}:   # GUI view state: the master hides operands, a replica has no view
                        continue
                    same_geometry = (props == ["Shape"] and digest.shape_signature(mo.Shape) == digest.shape_signature(ro.Shape))
                    (maps_only if same_geometry else geometry).append(oid)
                    if len(detail) < 3:
                        detail.append("%s (%s) props %s%s" % (mo.Name, mo.TypeId, props,
                                                              " geometry equal, element map differs" if same_geometry else ""))
                counts[name] = (len(geometry), len(maps_only))
            finally:
                FoamApp.closeDocument(reopened.Name)
                FoamApp.closeDocument(master_copy.Name)
            if geometry or (maps_only and STRICT_MAPS):
                verdict[name] = "DRIFT (%d objects with other differences, %d element-map-only; %s)" % (
                    len(geometry), len(maps_only), "; ".join(detail))
            elif maps_only:
                verdict[name] = "in-sync (%d objects differ only in their element map: %s)" % (len(maps_only), "; ".join(detail))
            else:
                verdict[name] = "in-sync"
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return verdict


samples, tally, drift_log = [], {}, []
collateral, details, unexpected_ops = {}, [], []
rig = None
start = time.time()
deadline = start + SECONDS
next_sample = start
baseline_bytes = None
docs = 0
first_bytes = []


def sample(label=""):
    row = {"t": round(time.time() - start, 1), "private_mb": round((private_bytes() or 0) / 1048576, 1),
           "workers": len([p for p, n in descendants().items() if "FoamCAD" in n]), "staging": len(staging()),
           "label": label}
    samples.append(row)
    print("  [INFO] t=%ss private %.1f MB workers %d staging %d %s" % (row["t"], row["private_mb"], row["workers"],
                                                                      row["staging"], label), flush=True)
    return row


try:
    while time.time() < deadline or docs < 2:
        s = Session(docs)
        rig = s.rig if not GUI else None
        docs += 1
        while s.ops < DOC_OPS and (time.time() < deadline or docs <= 2):
            batch = []
            for _ in range(rng.randint(3, 6)):
                kind = rng.choice(["box", "box", "cut", "cut", "cancel", "kill"])
                uid = "%d_%d" % (docs, s.ops)
                if kind == "box":
                    batch.append((kind, s.submit("box", name="B" + uid)))
                else:
                    base, tool = rng.choice(s.fixtures)
                    batch.append((kind, s.submit("cut", base=base, tool=tool, name="C" + uid)))
            if any(k in ("cancel", "kill") for k, _ in batch):
                pump(lambda: any(r.state == "running" for _k, r in batch), 30)
                pump(lambda: False, rng.uniform(0.1, 0.4))
                for kind, r in batch:
                    if kind == "cancel" and not r.done:
                        r.cancel()
                    elif kind == "kill" and not r.done and s.pool is not None:
                        slot = next((sl for sl in s.pool.slots.values() if sl.pid), None)
                        if slot is not None:
                            s.pool.kill(slot.name)
                            break
            pump(lambda: all(r.done for _k, r in batch), 300)
            disturbed = any(k in ("cancel", "kill") for k, _ in batch)
            for kind, r in batch:
                outcome = r.outcome if r.done else "TIMEOUT"
                key = "%s:%s" % (kind, outcome)
                tally[key] = tally.get(key, 0) + 1
                if outcome == "crashed" and disturbed:
                    collateral[outcome] = collateral.get(outcome, 0) + 1
                    details.append(r.detail)
                elif outcome not in EXPECTED:
                    unexpected_ops.append((kind, outcome, r.detail))
            if time.time() >= next_sample:
                sample("doc %d op %d" % (docs, s.ops))
                next_sample = time.time() + SAMPLE_S
        verdict = drift_probe(s)
        drift_log.append({"doc": docs, "t": round(time.time() - start, 1), "replicas": verdict})
        print("  [INFO] doc %d closed after %d ops; replicas %s" % (docs, s.ops, verdict), flush=True)
        s.close()
        rig = None
        pump(lambda: False, 0.5)
        if docs == 2:
            baseline_bytes = private_bytes()
            sample("baseline after 2 documents")
    final = sample("final")
    # leaks, after the last pool closed
    leaked = {}
    pump(lambda: not [p for p, n in descendants().items() if "FoamCAD" in n], 30)
    leaked = {p: n for p, n in descendants().items() if "FoamCAD" in n}
    left = staging()
    growth = (private_bytes() or 0) - (baseline_bytes or 0)
    unexpected = unexpected_ops
    drifted = [(d["doc"], n, v) for d in drift_log for n, v in d["replicas"].items()
               if str(v).startswith(("DRIFT", "RESYNC"))]
    checked = sum(1 for d in drift_log for v in d["replicas"].values() if str(v).startswith("in-sync"))
    map_only = sum(1 for d in drift_log for v in d["replicas"].values() if "differ only in their element map" in str(v))
    report.data.update(mode="gui" if GUI else "headless", seconds=round(time.time() - start, 1), documents=docs,
                       tally=tally, collateral_crashes=collateral, crash_details=sorted(set(details)), samples=samples, drift=drift_log, growth_mb=round(growth / 1048576, 1),
                       leaked_processes=leaked, staging_left=left, unexpected_outcomes=unexpected)
    report.info("tally %s" % tally)
    report.info("crashed ops in batches where this soak cancelled/killed a worker (tolerated, counted): %s %s" % (
        collateral, sorted(set(details))))
    report.check(not drifted and checked > 0, "no replica drift (%d replica comparisons in sync, %d of them with element-map-only differences; %d drifted)" % (
        checked, map_only, len(drifted)))
    report.check(growth < MEM_LIMIT, "private-bytes growth after warm-up %.1f MB < %d MB (%s process)" % (
        growth / 1048576, MEM_LIMIT // 1048576, "GUI" if GUI else "FoamCADCmd master"))
    report.check(not leaked, "no leaked worker process after the last pool closed (%s)" % leaked)
    report.check(not left, "no staging folder left under %s (%s)" % (TEMP, left[:10]))
    report.check(not unexpected, "no unexpected outcome (outside batches with a cancel/kill) (%s)" % unexpected[:5])
    report.check(not any(k.endswith("TIMEOUT") for k in tally), "no operation timed out")
finally:
    report.finish()
