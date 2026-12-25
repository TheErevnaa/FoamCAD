# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2473/2474: a routed (OffloadService) edit of the pavilion's damaged vents50 body heals it in the worker.

The pavilion saved before build 3 carries refine's 4.07e7 mm tolerances on Pavilion_Shell_vents50. Every offload
task kind that can take it (Cut, Fuse, Common: base or tool; Fillet and planar Pull: base) runs through a real
OffloadService worker (FoamCADCmd). The worker heals the operand and computes on it (offload_compute,
payload["healed"]); BUG-2488: it also rebuilds the body's long location chains
(closure_health.reclosed, 13 on vents50), and the owner thread only installs the one repaired BREP in the edit's
own undo step (dispatch._heal_inherited). Checked per kind: committed, the repair warning, the healed body installed (tolerance
< 0.1 mm), the result valid as the worker attested it, no heal on the owner thread (heal_s < 1 s, heal memo
cleared before each owner slice), and owner-thread time. Then a second edit of the healed body (no second
heal) and undo of both: undo restores the body exactly as it was before the first edit, damage included, because
the repair is part of that edit's undo step; redo brings the healed body back.

The source file is copied, never written. CASES=cut,fuse,common,common_plain,fillet,fillet_box,pull,second,placed
(default: all of these; placed_pull, opt-in, the Pull on the placed body; fillet_box: the Fillet kind on a small box given 5 mm tolerances; placed: the Cut on the body moved
and turned by its Placement, which the repair keeps, with the body where it was).
Run:  foamcadcmd Test/offload_heal_pavilion_check.py
"""
import os
import queue
import shutil
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import check, finish, mm  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

from foamcad.cad import closure_health  # noqa: E402
from foamcad.cad import tolerance_health as th  # noqa: E402
from foamcad.facade import Actor, Command, Source  # noqa: E402
from foamcad.offload import service as service_module  # noqa: E402
from foamcad.offload.service import OffloadService  # noqa: E402

SOURCE = Path(r"N:\FoamCAD\Pavilion_Shell.FCStd")
BODY = "Pavilion_Shell_vents50"
MODULE = Path(__file__).resolve().parents[1]
CASES = [c for c in os.environ.get("CASES", "cut,fuse,common,common_plain,fillet,fillet_box,pull,second,placed").split(",")
         if c]
REPAIRED = "tolerances were repaired"
NORMALISED = "internal form was rebuilt so edits on it run faster"

payloads = []  # every worker payload the service turns into a PrecomputedResult


class _Recording(service_module.PrecomputedResult):
    def __init__(self, directory, task, payload):
        super().__init__(directory, task, payload)
        payloads.append(payload)


service_module.PrecomputedResult = _Recording


class Rig:
    """A copy of the pavilion with vents50 (and a box tool) only, a facade, and an OffloadService whose worker is
    a real FoamCADCmd process importing this tree's foamcad."""

    def __init__(self, tmp):
        self.copy = os.path.join(tmp, "pavilion_%s.FCStd" % uuid4().hex[:6])
        shutil.copy2(SOURCE, self.copy)
        self.doc = FoamApp.openDocument(self.copy)
        for obj in list(self.doc.Objects):
            if obj.Name != BODY:
                try:
                    self.doc.removeObject(obj.Name)
                except Exception:  # noqa: BLE001 - already gone with its parent
                    pass
        self.doc.recompute()
        self.doc.UndoMode = 1
        self.doc.clearUndos()
        facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(), document=self.doc)
        register_all(facade)
        register_direct(facade)
        self.facade = facade
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(MODULE) + os.pathsep + environment.get("PYTHONPATH", "")
        executable = Path(FoamApp.getHomePath()) / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
        from Host.offload_launcher import OffloadLauncher  # noqa: PLC0415

        self.posts = queue.Queue()
        self.service = OffloadService(facade, OffloadLauncher(os.path.join(tmp, "work"), executable, MODULE,
                                                              environment), self.posts.put)

    def body(self):
        return self.doc.getObject(BODY)

    def tool(self, name, size, at):
        box = self.doc.addObject("Part::Feature", name)
        box.Shape = Part.makeBox(size, size, size, at - FoamApp.Vector(size / 2, size / 2, size / 2))
        box.purgeTouched()
        return name

    def run(self, command_id, **params):
        """Submit through the service and pump its owner-thread posts; returns (job, owner slices in ms)."""
        command = Command(command_id, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params)
        del payloads[:]
        slices = []
        started = time.perf_counter()
        job = self.service.submit(command)
        slices.append(("submit", (time.perf_counter() - started) * 1000.0))
        end = time.time() + 600
        while not job.done.is_set() and time.time() < end:
            try:
                post = self.posts.get(timeout=0.02)
            except queue.Empty:
                continue
            th._HEALED.clear()  # noqa: SLF001 - nothing measured in the worker may be reused here
            begun = time.perf_counter()
            post()
            slices.append((getattr(post, "__qualname__", "post"), (time.perf_counter() - begun) * 1000.0))
        return job, slices


def judged(rig, label, job, slices, healed_expected=True, name=BODY, limit_ms=3000.0, reclose_expected=None,
           blend=False):
    """The common verdict of one routed edit; returns the CommandResult or None."""
    total = sum(ms for _n, ms in slices)
    largest = max(slices, key=lambda s: s[1])
    result = job.result
    status = getattr(getattr(result, "status", None), "value", None)
    print(f"    {label}: outcome {job.outcome}, {job.detail[:200]!r}; owner {total:.0f} ms, largest "
          f"{largest[1]:.0f} ms ({largest[0]}); timings {({k: round(v, 3) for k, v in job.timings.items()})}",
          flush=True)
    if not check(status == "COMMITTED", f"{label}: committed through the worker ({status}, {job.detail[:160]})"):
        return None
    payload = payloads[-1] if payloads else {}
    sent = payload.get("healed") or {}
    heal_s = (result.timings or {}).get("heal_s", 0.0)
    after = th.max_tolerance(rig.doc.getObject(name).Shape)
    if reclose_expected is None:  # BUG-2488: the pavilion body carries long location chains; a box does not
        reclose_expected = healed_expected and name == BODY
    entry = sent.get(name) or {}
    if healed_expected:
        warned = [w for w in result.warnings if REPAIRED in w]
        check(bool(entry.get("healed")), f"{label}: the worker healed {name} (to "
                                         f"{(entry.get('healed') or {}).get('max_tolerance_after_mm')} mm)")
        check(bool(warned), f"{label}: the repair warning: {warned[:1]}")
        check(any(r.identifier == name for r in result.modified), f"{label}: {name} listed as modified")
    if reclose_expected:
        normalised = [w for w in result.warnings if NORMALISED in w]
        check(bool(entry.get("reclosed")), f"{label}: the worker rebuilt {name} "
                                           f"({(entry.get('reclosed') or {}).get('faces_reclosed')} part(s) simplified)")
        check(bool(normalised), f"{label}: the rebuild warning: {normalised[:1]}")
        check(closure_health.unclosed(rig.doc.getObject(name).Shape) == 0,
              f"{label}: {name} installed rebuilt (no long location chain left)")
    if not healed_expected and not reclose_expected:
        check(not sent and not any(REPAIRED in w or NORMALISED in w for w in result.warnings),
              f"{label}: nothing repaired again (payload healed {sent}, warnings {len(result.warnings)})")
    check(after < 0.1, f"{label}: {name} installed healed, max tolerance {after:.4g} mm")
    check(heal_s < 1.0, f"{label}: no heal on the owner thread (heal_s {heal_s:.2f} s: the BREP load only)")
    check(payload.get("valid") is True, f"{label}: the worker attests the result valid")
    created = rig.doc.getObject(result.created[-1].identifier) if result.created else rig.doc.getObject(name)
    tol = th.max_tolerance(created.Shape)
    if blend:
        # a fillet's own geometry decides its tolerance (the r2 blend ends on the skin: 1.096 mm needed, 8.8e-5 mm
        # in the operand): the worker retolerances what the blend left (13.15 mm, BUG-2474), and the commit rule is
        # the bar, not the 0.1 mm of a Boolean or pull
        fault = th.tolerance_fault(created.Shape, after)
        check(fault is None and tol < 1.2, f"{label}: result max tolerance {tol:.4g} mm (the blend left "
                                           f"{payload.get('retoleranced_from_mm')} mm) within the commit rule ({fault})")
    else:
        check(tol < 0.1, f"{label}: result max tolerance {tol:.4g} mm")
    check(total < limit_ms, f"{label}: owner thread {total:.0f} ms in all, largest slice {largest[1]:.0f} ms "
                            f"(bound {limit_ms:.0f} ms)")
    return result


print("offload_heal_pavilion_check: routed edits of the damaged vents50 body", flush=True)
if not SOURCE.exists():
    check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % SOURCE)
else:
    tmp = tempfile.mkdtemp(prefix="foamcad-offload-heal-")
    try:
        for case in CASES:
            print(f"[{case}]", flush=True)
            rig = Rig(tmp)
            before = th.max_tolerance(rig.body().Shape)
            check(th.damaged(rig.body().Shape), f"{case}: the copy carries the damage ({before:.4g} mm)")
            corner = rig.body().Shape.Vertexes[0].Point
            if case in ("cut", "fuse", "common", "common_plain"):
                tool = rig.tool("Tool", 400.0, corner)
                operation = {"cut": "CAD.BOOLEAN.CUT", "fuse": "CAD.BOOLEAN.FUSE", "common": "CAD.BOOLEAN.COMMON",
                             "common_plain": "CAD.BOOLEAN.COMMON"}
                if case == "common":  # the damaged body as the tool, the box as the base
                    # build 2's refine moves faces of this result off their surfaces (overrun_faces), so the worker's
                    # shape is not used; build 3's modelRefine.cpp fix (BUG-2474) is what this case waits for
                    job, slices = rig.run(operation[case], base=tool, tool=BODY)
                elif case == "common_plain":  # the same without refine: the heal path on any build
                    job, slices = rig.run(operation[case], base=tool, tool=BODY, refine=False)
                else:
                    job, slices = rig.run(operation[case], base=BODY, tool=tool)
                judged(rig, case, job, slices)
            elif case == "placed":
                body = rig.body()
                body.Placement = FoamApp.Placement(FoamApp.Vector(1000.0, -2000.0, 300.0),
                                                   FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30.0))
                body.purgeTouched()
                rig.doc.clearUndos()
                placement, box = body.Placement, body.Shape.BoundBox
                tool = rig.tool("Tool", 400.0, body.Shape.Vertexes[0].Point)
                job, slices = rig.run("CAD.BOOLEAN.CUT", base=BODY, tool=tool)
                judged(rig, "placed cut", job, slices)
                after_box = rig.body().Shape.BoundBox
                check(rig.body().Placement.isSame(placement, 1e-9),
                      f"placed: the repair keeps {BODY}'s Placement ({rig.body().Placement} against {placement})")
                spread = max(abs(a - b) for a, b in zip(
                    (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax),
                    (after_box.XMin, after_box.YMin, after_box.ZMin, after_box.XMax, after_box.YMax, after_box.ZMax)))
                check(spread < 1e-3, f"placed: {BODY} stays where it was (world bounding box moved {spread:.3g} mm)")
            elif case == "fillet":
                # Edge3972: a straight edge between two walls of one vent (searching for one took 100 s on the
                # damaged body), confirmed here
                edge = 3972
                picked = rig.body().Shape.Edges[edge - 1]
                check(picked.Curve.TypeId == "Part::GeomLine" and picked.Length > 20.0,
                      f"fillet: a vent corner edge to blend (Edge{edge}, {picked.Length:.1f} mm)")
                job, slices = rig.run("CAD.FILLET", base=BODY, edges=[edge], radius=mm(2.0))
                judged(rig, f"fillet Edge{edge} r2", job, slices, blend=True)
            elif case == "fillet_box":  # the same task kind on a small damaged body: seconds instead of minutes
                box = Part.makeBox(100.0, 100.0, 100.0)
                box.fixTolerance(5.0)
                damaged = rig.doc.addObject("Part::Feature", "DamagedBox")
                damaged.Shape = box
                damaged.purgeTouched()
                check(th.damaged(damaged.Shape), f"fillet_box: damaged ({th.max_tolerance(damaged.Shape):.4g} mm)")
                job, slices = rig.run("CAD.FILLET", base="DamagedBox", edges=[1], radius=mm(5.0))
                judged(rig, "fillet_box Edge1 r5", job, slices, name="DamagedBox")
            elif case == "pull":
                job, slices = rig.run("DIRECT.PULL.PLANAR", base=BODY, faces=[1647], distance=mm(437.2))
                # the worker also sends the body signature, the shaped-neighbour answer and the relation faces, so
                # the owner only creates and records the node (0.5 s in all on vents50, was 3.7 s)
                done = judged(rig, "pull Face1647 +437.2", job, slices)
                shaped = [w for w in (done.warnings if done is not None else []) if "drafted or rounded" in w]
                # the worker's answer (payload shaped_neighbours) is the in-process one: the skins beside the jamb
                # listed by face number (direct.handlers._shaped_neighbours), whichever body walked its edges
                check(any("Face3, Face1999" in w for w in shaped), f"pull: the shaped-neighbour warning {shaped[:1]}")
            elif case == "placed_pull":  # opt-in: the Pull compute path on the moved and turned body (BUG-2497)
                body = rig.body()
                body.Placement = FoamApp.Placement(FoamApp.Vector(1000.0, -2000.0, 300.0),
                                                   FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30.0))
                body.purgeTouched()
                rig.doc.clearUndos()
                placement = body.Placement
                job, slices = rig.run("DIRECT.PULL.PLANAR", base=BODY, faces=[1647], distance=mm(437.2))
                judged(rig, "placed pull Face1647 +437.2", job, slices)
                result = rig.body().Shape
                check(rig.body().Placement.isSame(placement, 1e-9),
                      f"placed pull: {BODY} keeps its Placement ({rig.body().Placement} against {placement})")
                check(th.valid_in_own_frame(result),
                      f"placed pull: the committed body is valid by the rule (in its own frame; as placed "
                      f"{result.isValid()})")
            elif case == "second":
                far = rig.tool("Far", 100.0, corner - FoamApp.Vector(5000.0, 5000.0, 5000.0))
                near = rig.tool("Tool", 400.0, corner)
                rig.doc.clearUndos()
                job, slices = rig.run("CAD.BOOLEAN.FUSE", base=BODY, tool=far)
                first = judged(rig, "first edit (fuse a box apart)", job, slices)
                healed_shape = rig.body().Shape.copy()
                job, slices = rig.run("CAD.BOOLEAN.CUT", base=BODY, tool=near)
                # the box fused before is rebuilt with the cut body on the owner thread, as any later feature is
                judged(rig, "second edit (cut)", job, slices, healed_expected=False, limit_ms=20000.0)
                rig.doc.undo()
                check(th.max_tolerance(rig.body().Shape) < 0.1, "undo of the second edit: the body stays healed")
                rig.doc.undo()
                restored = th.max_tolerance(rig.body().Shape)
                check(abs(restored - before) <= 1e-6 * before and closure_health.unclosed(rig.body().Shape) > 0,
                      f"undo of the first edit: the body as it was before it, damage and location chains "
                      f"included ({restored:.4g} mm): the repair is part of that edit's undo step")
                rig.doc.redo()
                again = th.max_tolerance(rig.body().Shape)
                check(first is not None and abs(again - th.max_tolerance(healed_shape)) < 1e-9
                      and closure_health.unclosed(rig.body().Shape) == 0,
                      f"redo of the first edit: the healed, normalised body is back ({again:.4g} mm)")
            FoamApp.closeDocument(rig.doc.Name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
finish("offload_heal_pavilion_check")
