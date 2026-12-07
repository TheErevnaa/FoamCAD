# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the live-session base checkpoint cost.

An agent command in the live GUI takes a full base checkpoint when a recipe
part starts: the first command, and the first one after a native change. On
the 57 MB quadcopter that copy took ~18 s. Through the real live-session
dispatch (reconcile + suspend), each request sent from a worker thread as
an MCP client's arrives (BUG-3528), this times both checkpoints, checks that the
user's Document save preferences are unchanged afterwards, that each copy
matches its recorded SHA-256 and uses binary BREP, and that the copy reopens
with the same objects and solid volume as the model it was taken from.

FOAMCAD_CKPT_MODEL names a COPY of a large model to open; without it the
check builds a small model.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import agent_execute  # noqa: E402 - BUG-3528: the request comes from a worker thread, as over MCP
import os
import sys
import time
import traceback
import uuid
import zipfile
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.agent_session import LiveAgentSession
    from Gui.commands import invoke, session
    from foamcad.agent import workflow
    from foamcad.agent.protocol import ApiRequest
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.8):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def solids(doc):
        return round(sum(o.Shape.Volume for o in doc.Objects
                         if hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Solids), 3)

    group = FoamApp.ParamGet(workflow._DOCUMENT_PREFERENCES)

    def preferences():
        return ({k: group.GetInt(k) for k in group.GetInts()},
                {k: group.GetBool(k) for k in group.GetBools()})

    timings, states, records = [], [], []
    original = workflow.WorkflowService.checkpoint

    def timed(self, label):
        # BUG-106: this reference volume (every shape's) is the check's own cost,
        # inside execute_command; it is timed apart and left out of the total.
        start = time.perf_counter()
        states.append((len(self.facade.document.Objects), solids(self.facade.document)))
        spent["check volume"] = spent.get("check volume", 0.0) + time.perf_counter() - start
        start = time.perf_counter()
        try:
            record = original(self, label)
            records.append(record)
            return record
        finally:
            timings.append(time.perf_counter() - start)

    from Gui import history_observer
    from foamcad.facade import Facade
    spent = {}

    def timing(owner, name):
        inner = getattr(owner, name)

        def wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                return inner(*args, **kwargs)
            finally:
                spent[name] = spent.get(name, 0.0) + time.perf_counter() - start
        setattr(owner, name, wrapper)
        return inner

    restore = [(history_observer.HistoryObserver, "reconcile",
                timing(history_observer.HistoryObserver, "reconcile")),
               (Facade, "execute", timing(Facade, "execute"))]

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = live = None
    opened = []
    workflow.WorkflowService.checkpoint = timed
    try:
        model = os.environ.get("FOAMCAD_CKPT_MODEL", "")
        if model:
            start = time.perf_counter()
            doc = FoamApp.openDocument(model)
            print("opened %s: %d objects in %.1f s" % (Path(model).name, len(doc.Objects),
                                                       time.perf_counter() - start), flush=True)
        else:
            doc = FoamApp.newDocument("CheckpointCostGUI")
            FoamApp.setActiveDocument(doc.Name)
            for k in range(3):
                _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name=f"Block{k}", length=mm(10 + k),
                       width=mm(10), height=mm(10)))
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        before = preferences()
        live = LiveAgentSession(session(doc))
        service = live.service

        def run(op, **params):
            request = ApiRequest(operation_id=op, params=params, expected_revision=service.revision,
                                 request_id=str(uuid.uuid4()), note="checkpoint cost", group="Perf")
            spent.clear()
            start = time.perf_counter()
            result = agent_execute(service, request)
            total =time.perf_counter() - start - spent.get("check volume", 0)
            print("  %s: total %.2f s = reconcile %.2f s + facade op %.2f s + checkpoint/recording/other"
                  " (excluded: the check's own volume sum %.2f s)"
                  % (op, total, spent.get("reconcile", 0), spent.get("execute", 0),
                     spent.get("check volume", 0)), flush=True)
            return result, total

        result, total = run("CAD.SKETCH.CREATE", name="CkptA", plane="XY", position=[mm(0), mm(0), mm(500)])
        check("first agent command commits (%s) in %.2f s; base checkpoint %.2f s"
              % (result.status, total, timings[-1] if timings else -1),
              result.ok and len(timings) == 1)
        result, total = run("CAD.SKETCH.GEOMETRY.CREATE", sketch="CkptA", geometry="line",
                            start=[mm(0), mm(0)], end=[mm(10), mm(0)])
        check("the next command takes no checkpoint (%s in %.2f s)" % (result.status, total),
              result.ok and len(timings) == 1)
        native = doc.addObject("Part::Box", "NativeBox")
        native.Placement.Base = FoamApp.Vector(0, 0, -400)
        doc.recompute()
        settle()
        result, total = run("CAD.SKETCH.GEOMETRY.CREATE", sketch="CkptA", geometry="line",
                            start=[mm(10), mm(0)], end=[mm(10), mm(10)])
        # BUG-105: the revision read after the native edit is current, so the
        # first try commits; it used to be refused once as stale.
        check("after a native edit the command commits first time (%s%s) in %.2f s with a new base "
              "checkpoint %.2f s" % (result.status, "" if result.ok else ": " + (result.message or "")[:160],
                                     total, timings[-1] if len(timings) > 1 else -1),
              result.ok and len(timings) == 2)
        seen = service.revision
        native.Placement.Base = FoamApp.Vector(0, 0, -450)  # a change the agent has not read
        doc.recompute()
        settle()
        lines = len(doc.getObject("CkptA").Geometry)
        result = agent_execute(service, ApiRequest(
            operation_id="CAD.SKETCH.GEOMETRY.CREATE", expected_revision=seen, request_id=str(uuid.uuid4()),
            params={"sketch": "CkptA", "geometry": "line", "start": [mm(10), mm(10)], "end": [mm(0), mm(10)]}))
        codes = [e.get("code") for e in result.errors or []]
        check("a request still holding the revision from before a later native edit is refused (%s) "
              "and changes nothing" % codes,
              not result.ok and "STALE_REVISION" in codes
              and len(doc.getObject("CkptA").Geometry) == lines and len(timings) == 2)
        check("the user's Document save preferences are unchanged", preferences() == before)

        for record, (count, volume) in zip(records, states):
            path = Path(service.workflow.located(record)["path"])  # .foamcad since the rebrand (BUG-3528)
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
            binary = sum(1 for n in names if n.endswith(".bin"))
            text = sum(1 for n in names if n.endswith(".brp"))
            check("checkpoint %s: SHA-256 matches, %d binary / %d text BREP entries, %.1f MB"
                  % (record["id"][:8], binary, text, path.stat().st_size / 1e6),
                  workflow._sha256(path) == record["sha256"] and binary > 0 and text == 0)
            start = time.perf_counter()
            copy = FoamApp.openDocument(str(path), True)  # hidden
            opened.append(copy.Name)
            check("it reopens in %.1f s with %d objects (model had %d), solid volume %s (model %s)"
                  % (time.perf_counter() - start, len(copy.Objects), count, solids(copy), volume),
                  len(copy.Objects) == count and solids(copy) == volume
                  and not [o for o in copy.Objects if "Invalid" in o.State])
            name = copy.Name
            FoamApp.closeDocument(name)
            opened.remove(name)
        check("two base checkpoints were taken (%d)" % len(records), len(records) == 2)
        recipes = service.workflow.store.snapshot()[0]
        bases = {cp["id"] for recipe in recipes.values() for cp in recipe.get("checkpoints", [])}
        check("each is the base checkpoint of a recorded recipe part",
              records and all(record["id"] in bases for record in records))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        workflow.WorkflowService.checkpoint = original
        for owner, name, inner in restore:
            setattr(owner, name, inner)
        for name in opened:
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        if live is not None:
            live.stop()
        try:
            if doc is not None and FoamApp.getDocument(doc.Name):
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("CHECKPOINT COST GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "checkpoint_cost_gui_check"):
    sys.exit(main())
