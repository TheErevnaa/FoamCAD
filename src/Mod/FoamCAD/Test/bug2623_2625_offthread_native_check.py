# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2623 / BUG-2624 / BUG-2625: the three GUI-blocking repairs and enclosures, native check (FoamCADCmd).

[1] BUG-2623 PREP.FIX `refuse_unchanged` (what Fix All now sends instead of a DRY_RUN first): a fixable body commits
    one revision; a body with nothing fixable is refused with the findings still open named, the document and the
    head unchanged, after one analysis (the DRY_RUN path analysed twice and ran every stage twice); the default
    (no flag) still commits as before. Both run routed through a Scheduler on loopback workers too.
[2] BUG-2624 the enclosure operations are cheap (the 63-70 s was the 3D view's mesh of the 60 m sphere, now built
    in the background above Mod/Part/BackgroundMeshNodes -- gtest DisplayMesh.cpp): SPHERE / CYLINDER stay instant,
    BOX is routed; the sphere through the scheduler is the circumscribing one, one undo step.
[3] BUG-2625 `_deviation` skips the vertexes that stayed at a source vertex: equal to the per-vertex distToShape on
    moved and unmoved shapes; PREP.ORIENT_FIX on an inside-out box flips the volume with deviation 0 and no
    change_regions booleans; on the pavilion (when the STEP is present) the DRY_RUN finishes, PLANNED, deviation 0
    (was 12 min of distToShape, then 7+ min of booleans, then a refusal for an '8 mm' volume-noise deviation).
[4] static: Fix All sends one EXECUTE with refuse_unchanged and no DRY_RUN; Fix Orientation is an options tool
    (background preview, routed apply), with no modal question and no synchronous preview.

Run:  FoamCADCmd Test/bug2623_2625_offthread_native_check.py   (a module run; main() is called at the bottom)
"""
from __future__ import annotations

import ast
import os
import time
from pathlib import Path
from uuid import uuid4

from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.prep import auto, diagnose  # noqa: E402
from foamcad.prep import handlers as prep_handlers  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.sched import state_mirror  # noqa: E402
from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or "N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step"


def unsewn(doc, name):
    """Six faces that are not sewn: Check lists a fixable finding and Fix stitches them."""
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makeCompound(list(Part.makeBox(20, 20, 20).Faces))
    return obj


def open_shell(doc, name):
    """Five faces of a box: open, nothing an automatic stage closes."""
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.Shell(Part.makeBox(20, 20, 20, V(80, 0, 0)).Faces[:5])
    return obj


def report_of(result):
    return next((a.payload for a in result.artifacts if a.kind == "fix_report"), {})


def counting_analyze():
    calls = []
    real = diagnose.analyze

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    diagnose.analyze = counted
    return calls, lambda: setattr(diagnose, "analyze", real)


def fix_direct():
    print("[1] BUG-2623 PREP.FIX refuse_unchanged (in process)")
    env = Env("fix2623")
    register_prep(env.facade)
    unsewn(env.doc, "Loose")
    open_shell(env.doc, "Hopeless")
    env.doc.recompute()

    head = env.graph.head
    r = env.run("PREP.FIX", target="Loose", refuse_unchanged=True)
    check((r.succeeded or r.needs_review) and len(r.created) == 1 and report_of(r).get("changed") is True
          and env.graph.get(env.graph.head).parent == head,
          f"a fixable body commits one revision ({r.status.value}: {r.message})")

    head, names = env.graph.head, sorted(o.Name for o in env.doc.Objects)
    calls, restore = counting_analyze()
    try:
        r = env.run("PREP.FIX", quiet=True, target="Hopeless", refuse_unchanged=True)
    finally:
        restore()
    check(not (r.succeeded or r.needs_review) and "nothing to fix on Hopeless" in (r.message or "")
          and "Still open after trying:" in (r.message or ""),
          f"nothing fixable is refused, the open findings named: {r.status.value}: {r.message}")
    check(env.graph.head == head and sorted(o.Name for o in env.doc.Objects) == names,
          "the refusal leaves the head and the document unchanged")
    check(len(calls) == 1, f"the refusal analysed the body once (DRY_RUN + EXECUTE analysed it 4 times): {len(calls)}")

    r = env.run("PREP.FIX", target="Hopeless")
    check((r.succeeded or r.needs_review) and report_of(r).get("changed") is False
          and any("nothing changed" in w for w in r.warnings),
          f"without the flag PREP.FIX behaves as before (commits, warns nothing changed): {r.status.value}")


def scheduled_session(tag):
    doc = FoamApp.newDocument("S%s%s" % (tag, uuid4().hex[:4]))
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    for family in state_mirror.families():
        family.register_all(facade)
    queue = []
    executor = LoopbackExecutor(FoamAppApi(FoamApp), workers=1, verify=True)
    facade.scheduler = Scheduler(facade, executor, post=queue.append)
    return doc, facade, queue, executor


def submit(facade, queue, op, **params):
    command = Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params)
    kind = facade.scheduler.classify(command)
    receipt = facade.submit(command)
    deadline = time.monotonic() + 300
    while not receipt.done and time.monotonic() < deadline:
        while queue:
            queue.pop(0)()
        time.sleep(0.005)
    while queue:
        queue.pop(0)()
    return kind, receipt


def fix_routed():
    print("\n[1b] BUG-2623 the same through the scheduler (loopback worker)")
    doc, facade, queue, executor = scheduled_session("fix")
    unsewn(doc, "Loose")
    open_shell(doc, "Hopeless")
    doc.recompute()
    undo = doc.UndoCount
    kind, receipt = submit(facade, queue, "PREP.FIX", target="Hopeless", refuse_unchanged=True)
    result = receipt.result
    check(kind == "routed" and result is not None and not (result.succeeded or result.needs_review)
          and "nothing to fix on Hopeless" in (result.message or "") and doc.UndoCount == undo,
          f"routed refusal: {kind}, {getattr(result, 'message', receipt.outcome)}, undo +{doc.UndoCount - undo}")
    kind, receipt = submit(facade, queue, "PREP.FIX", target="Loose", refuse_unchanged=True)
    result = receipt.result
    check(kind == "routed" and result is not None and (result.succeeded or result.needs_review)
          and doc.UndoCount == undo + 1 and len(executor.sync_log) >= 1,
          f"routed fix commits one undo step: {kind}, {getattr(result, 'status', receipt.outcome)}, "
          f"undo +{doc.UndoCount - undo}")


def enclosures():
    print("\n[2] BUG-2624 enclosures: the operation is cheap, the display mesh is not")
    doc, facade, queue, _executor = scheduled_session("encl")
    body = doc.addObject("Part::Box", "Body")
    body.Length, body.Width, body.Height = 30, 20, 10
    doc.recompute()
    # The 63-70 s was the 3D view meshing the 60 m sphere (ViewProviderPartExt::updateVisual, 1 face so under
    # BackgroundMeshFaces); Mod/Part/BackgroundMeshNodes now sends it to the background (gtest DisplayMesh.cpp).
    # The operation itself stays instant: Part::Sphere::execute is microseconds.
    for op, want in (("CFD.ENCLOSURE.SPHERE", "instant"), ("CFD.ENCLOSURE.CYLINDER", "instant"),
                     ("CFD.ENCLOSURE.BOX", "routed")):
        command = Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, {"around": ["Body"]})
        check(facade.scheduler.classify(command) == want, f"{op} is {want}: {facade.scheduler.classify(command)}")
    big = Part.makeSphere(60247.0)
    started = time.perf_counter()
    sphere = Part.makeSphere(60247.0)
    check(time.perf_counter() - started < 0.5 and abs(sphere.Volume - big.Volume) < 1e-6 * big.Volume,
          "the pavilion's enclosure sphere itself is built in well under 0.5 s")
    undo = doc.UndoCount
    kind, receipt = submit(facade, queue, "CFD.ENCLOSURE.SPHERE", around=["Body"])
    result = receipt.result
    spheres = [o for o in doc.Objects if o.TypeId == "Part::Sphere"]
    want = (30 ** 2 + 20 ** 2 + 10 ** 2) ** 0.5 / 2
    check(result is not None and result.succeeded and len(spheres) == 1
          and abs(float(spheres[0].Radius) - want) < 1e-6 and doc.UndoCount == undo + 1,
          f"the routed sphere is the circumscribing one (radius {spheres[0].Radius if spheres else None}, want "
          f"{want:.6f}), one undo step (+{doc.UndoCount - undo}): {getattr(result, 'message', receipt.outcome)}")


def old_deviation(before, after):
    worst = 0.0
    for vertex in after.Vertexes:
        try:
            worst = max(worst, before.distToShape(vertex)[0])
        except Exception:  # noqa: BLE001
            continue
    return round(worst, 9)


def orientation():
    print("\n[3] BUG-2625 orientation fix")
    box = Part.makeBox(30, 20, 10)
    moved = box.copy()
    moved.translate(V(0, 0, 0.25))
    cut = box.cut(Part.makeCylinder(3, 10, V(15, 10, 0)))
    for label, before, after in (("unchanged", box, box.copy()), ("moved 0.25", box, moved), ("holed", box, cut)):
        new, old = prep_handlers._deviation(before, after), old_deviation(before, after)
        check(new == old, f"_deviation equals the per-vertex measure ({label}): {new} / {old}")

    env = Env("orient2625")
    register_prep(env.facade)
    inside_out = env.doc.addObject("Part::Feature", "InsideOut")
    inside_out.Shape = Part.makeBox(30, 20, 10).reversed()
    env.doc.recompute()
    r = env.run("PREP.ORIENT_FIX", target="InsideOut")
    record = next((a.payload for a in r.artifacts if a.kind == "operation_record"), {})
    check((r.succeeded or r.needs_review) and record.get("max_deviation_mm") == 0.0
          and (record.get("volume_after_mm3") or 0) > 0,
          f"an inside-out box: committed, deviation {record.get('max_deviation_mm')}, volume "
          f"{record.get('volume_before_mm3')} -> {record.get('volume_after_mm3')}")

    if not os.path.isfile(PAVILION):
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % PAVILION)
        return
    pavilion = env.doc.addObject("Part::Feature", "Pavilion")
    pavilion.Shape = Part.read(PAVILION)
    env.doc.recompute()
    started = time.perf_counter()
    r = env.facade.execute(Command(command_id="PREP.ORIENT_FIX", actor=Actor.USER, source=Source.GUI,
                                   expected_revision=env.graph.head, idempotency_key="pav-" + uuid4().hex,
                                   params={"target": "Pavilion"}, mode=ExecutionMode.DRY_RUN))
    seconds = time.perf_counter() - started
    record = next((a.payload for a in r.artifacts if a.kind == "operation_record"), {})
    print(f"    pavilion DRY_RUN {seconds:.1f} s: {r.status.value} {r.message[:160]}")
    check(r.status.value == "PLANNED" and record.get("max_deviation_mm") == 0.0,
          f"the pavilion DRY_RUN finishes ({seconds:.1f} s; was 12 min of distToShape per run): {r.status.value}, "
          f"deviation {record.get('max_deviation_mm')}")


def static_gui():
    print("\n[4] static: the GUI paths")
    repair = (HERE / "Gui" / "commands_repair.py").read_text(encoding="utf-8")
    tree = ast.parse(repair)
    fix_all = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "RepairFixAll")
    names = {n.attr if isinstance(n, ast.Attribute) else n.id for n in ast.walk(fix_all)
             if isinstance(n, (ast.Attribute, ast.Name))}
    calls = [n for n in ast.walk(fix_all) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "invoke"]
    check("DRY_RUN" not in names and len(calls) == 1
          and any(k.arg == "refuse_unchanged" and getattr(k.value, "value", None) is True for k in calls[0].keywords),
          "Fix All sends one EXECUTE with refuse_unchanged, no DRY_RUN")
    document = (HERE / "Gui" / "commands_document.py").read_text(encoding="utf-8")
    tree = ast.parse(document)
    orient = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "OrientFix")
    text = ast.get_source_segment(document, orient)
    check("QMessageBox" not in text and "show_options(" in text and "preview=" in text,
          "Fix Orientation is an options tool with a background preview, no modal question")


def main():
    fix_direct()
    fix_routed()
    enclosures()
    orientation()
    static_gui()
    finish("bug2623_2625_offthread_native_check")


main()
