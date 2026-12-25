# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3-L3 routing check: cfd, publish and drawing operations through the scheduler (headless).

The same command sequence runs twice on two documents:

  inline     ``Facade.submit`` on a facade with no scheduler (``FOAMCAD_EXECUTION=inline`` behaves the same)
  scheduled  ``Facade.submit`` on a facade with a loopback scheduler; PUB.* at BACKGROUND, the rest at USER

and the two must agree step by step: status, journal operation, created names, artifact kinds, object names,
shape volumes and the files written.  Then the BACKGROUND class is checked: with one worker busy, a queued
publish op starts after a later-queued user op.

Run:  FoamCADCmd Test/p3_l3_routing_check.py     (a module run, not __main__: main() is called at the bottom)
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.sched import Priority, state_mirror  # noqa: E402
from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
_failures: list = []


def check(label, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)
    if not ok:
        _failures.append(label)


def session(tag, *, scheduled, workers=2, deferred=False):
    doc = FoamApp.newDocument("L3%s%s" % (tag, uuid4().hex[:4]))
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    for family in state_mirror.families():
        family.register_all(facade)
    queue, executor = [], None
    if scheduled:
        executor = LoopbackExecutor(FoamAppApi(FoamApp), workers=workers, verify=True, deferred=deferred)
        facade.scheduler = Scheduler(facade, executor, post=queue.append)
    return doc, facade, queue, executor


def command(facade, op, params):
    return Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params)


def drain(queue):
    while queue:
        queue.pop(0)()


def steps(out_dir, which):
    """(operation, params, priority): `publish` is a plate with named regions, `model` the cfd and drawing ops."""
    plate = ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)), None)
    if which == "publish":
        faces = ["Plate.Face%d" % i for i in range(2, 7)]
        return [
            plate,
            ("SEM.SURFACE.CREATE", dict(name="Inlet", role="inlet", members=["Plate.Face1"]), None),
            ("SEM.SURFACE.CREATE", dict(name="Housing wall", role="wall", members=faces), None),
            ("SEM.VOLUME.CREATE", dict(name="Air", role="fluid_volume", members=["Plate"]), None),
            ("PUB.VALIDATE_PACKAGE", {}, Priority.USER),
            ("PUB.GENERATE_EXACT", dict(output_dir=os.path.join(out_dir, "exact")), Priority.BACKGROUND),
            ("PUB.GENERATE_TESSELLATION", dict(output_dir=os.path.join(out_dir, "tess")), Priority.BACKGROUND),
            ("PUB.PUBLISH_PACKAGE", dict(output_dir=os.path.join(out_dir, "pkg")), Priority.BACKGROUND),
        ]
    return [
        plate,
        ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Block", length=MM(20), width=MM(20), height=MM(20),
                                      position=(MM(100), MM(0), MM(0))), None),
        ("CFD.ENCLOSURE.BOX", dict(around=["Plate"], padding={"-x": MM(50), "+x": MM(300), "-y": MM(10),
                                                              "+y": MM(80), "-z": MM(0), "+z": MM(60)}), None),
        ("CFD.DETECT_OPENINGS", dict(walls=["Plate"]), None),
        ("CFD.INTERFACE_REPORT", dict(bodies=["Plate", "Block"]), None),
        ("DRAWING.NEW_SHEET", dict(name="Sheet", template="A3_Landscape"), None),
        ("DRAWING.VIEW.BASE", dict(sheet="Sheet", source="Plate", direction="front", name="Front"), None),
        ("DRAWING.VIEW.PROJECTED", dict(base="Front", direction="top", name="Top"), None),
        ("DRAWING.EXPORT.PDF", dict(sheet="Sheet", path=os.path.join(out_dir, "sheet.pdf")), None),
        ("DRAWING.EXPORT.SVG", dict(sheet="Sheet", path=os.path.join(out_dir, "sheet.svg")), None),
    ]


def fingerprint(doc, result, out_dir):
    names = sorted(o.Name for o in doc.Objects)
    shapes = {}
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is not None and not shape.isNull() and obj.TypeId.startswith("Part::"):
            shapes[obj.Name] = (round(shape.Volume, 6), len(shape.Faces))
    files = sorted(
        str(p.relative_to(out_dir)).replace("\\", "/") for p in Path(out_dir).rglob("*") if p.is_file())
    status = getattr(result.status, "value", str(result.status)) if result is not None else None
    # a refusal names region faces as "<document>#Body.FaceN": the document differs between the two runs
    message = ((result.message or "").replace(str(out_dir), "<out>").replace(doc.Name, "<doc>")
               if result is not None else None)
    created = sorted(getattr(c, "identifier", str(c)) for c in (result.created if result is not None else ()))
    kinds = sorted(a.kind for a in (result.artifacts if result is not None else ()))
    return dict(status=status, message=message, created=created, kinds=kinds, names=names, shapes=shapes,
                files=files)


def run_sequence(label, scheduled, out_dir, which):
    doc, facade, queue, executor = session(label, scheduled=scheduled)
    results = []
    for op, params, priority in steps(out_dir, which):
        thens = []
        options = {} if priority is None else {"priority": priority}
        receipt = facade.submit(command(facade, op, params), then=thens.append, **options)
        deadline = time.monotonic() + 600
        while not receipt.done and time.monotonic() < deadline:
            drain(queue)
            time.sleep(0.005)
        drain(queue)
        result = receipt.result
        results.append((op, receipt, thens, fingerprint(doc, result, out_dir)))
    return doc, facade, executor, results


def compare():
    base = Path(tempfile.mkdtemp(prefix="foamcad_p3l3_"))
    for which in ("publish", "model"):
        out_a, out_b = base / (which + "_inline"), base / (which + "_scheduled")
        out_a.mkdir()
        out_b.mkdir()
        print("[1:%s] inline run, then scheduled run (BACKGROUND for PUB.*)" % which)
        _doc_a, fa, _ea, inline = run_sequence("i", False, str(out_a), which)
        _doc_b, fb, executor, scheduled = run_sequence("s", True, str(out_b), which)
        for (op, ra, ta, fa_), (_op, rb, tb, fb_) in zip(inline, scheduled):
            check("%s: receipt done, then() ran once (inline, scheduled)" % op,
                  ra.done and len(ta) == 1 and rb.done and len(tb) == 1,
                  "inline %s/%d, scheduled %s/%d outcome=%s %s" % (ra.state, len(ta), rb.state, len(tb), rb.outcome,
                                                                   rb.detail or ""))
            same = [key for key in ("status", "message", "created", "kinds", "names", "shapes", "files")
                    if fa_[key] == fb_[key]]
            diff = [key for key in ("status", "message", "created", "kinds", "names", "shapes", "files")
                    if fa_[key] != fb_[key]]
            check("%s (%s): inline and scheduled agree" % (op, fa_["status"]), not diff,
                  "differs in %s: %s" % (diff, [(fa_[k], fb_[k]) for k in diff]) if diff else "")
        ops_a = [e.command_id for e in fa.journal]
        ops_b = [e.command_id for e in fb.journal]
        check("%s: journal operations agree" % which, ops_a == ops_b, "%r | %r" % (ops_a, ops_b))
        routed = len(executor.sync_log)
        check("%s: non-instant operations went to a worker" % which, routed >= 3, "%d worker runs" % routed)
        if which == "publish":
            written = [op for op, _r, _t, f in scheduled if op.startswith("PUB.G") or op == "PUB.PUBLISH_PACKAGE"]
            check("publish: the generators committed and wrote files",
                  bool(written) and all(f["status"] == "COMMITTED" for op, _r, _t, f in scheduled if op in written)
                  and any(name.startswith("pkg/") for name in scheduled[-1][3]["files"]),
                  str([(op, f["status"]) for op, _r, _t, f in scheduled if op in written]))


def priority_order():
    print("\n[2] BACKGROUND queues behind a later USER operation")
    doc, facade, queue, executor = session("p", scheduled=True, workers=1, deferred=True)

    def go(op, params, **options):
        return facade.submit(command(facade, op, params), **options)

    first = go("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)))
    executor.complete_all()
    drain(queue)
    check("fixture committed", first.done and str(first.outcome).lower() == "committed", str(first.outcome))
    blocker = go("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Hold", length=MM(10), width=MM(10), height=MM(10)))
    background = go("PUB.VALIDATE_PACKAGE", {}, priority=Priority.BACKGROUND)
    # D2 (BUG-3643): DRAWING.NEW_SHEET is an instant op and no longer queues, so a queued USER op is a box
    user = go("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Later", length=MM(10), width=MM(10), height=MM(10)))
    check("blocker is running, the others wait", blocker.state == "running" and background.state == "queued"
          and user.state == "queued", "%s %s %s" % (blocker.state, background.state, user.state))
    started = []
    original = executor.start

    def spy(task, threads):
        started.append(task.command.command_id)
        return original(task, threads)

    executor.start = spy
    executor.complete_all()
    drain(queue)
    for _ in range(4):
        executor.complete_all()
        drain(queue)
    check("the user operation started before the earlier-queued BACKGROUND one",
          started[:2] == ["CAD.PRIMITIVE.CREATE", "PUB.VALIDATE_PACKAGE"], str(started))
    check("all three finished", blocker.done and background.done and user.done,
          "%s %s %s" % (blocker.state, background.state, user.state))


def inline_flag():
    print("\n[3] FOAMCAD_EXECUTION=inline with a scheduler attached")
    doc, facade, queue, executor = session("f", scheduled=True)
    os.environ["FOAMCAD_EXECUTION"] = "inline"
    try:
        seen = []
        receipt = facade.submit(command(facade, "CAD.PRIMITIVE.CREATE",
                                        dict(kind="box", name="A", length=MM(10), width=MM(10), height=MM(10))),
                                then=seen.append)
        check("receipt is done before submit returns", receipt.done and len(seen) == 1)
        check("nothing was sent to a worker", not executor.sync_log, str(executor.sync_log))
        receipt = facade.submit(command(facade, "PUB.VALIDATE_PACKAGE", {}), then=seen.append,
                                priority=Priority.BACKGROUND)
        check("a publish op runs inline too", receipt.done and len(seen) == 2)
    finally:
        os.environ.pop("FOAMCAD_EXECUTION", None)


def main():
    print("=" * 72)
    print("PLAN-019 P3-L3 routing check (cfd + publish + drawing)")
    print("=" * 72)
    compare()
    priority_order()
    inline_flag()
    print("\n%s: %d failure(s)" % ("FAIL" if _failures else "PASS", len(_failures)))
    for item in _failures:
        print("   -", item)
    return 1 if _failures else 0


status = main()
