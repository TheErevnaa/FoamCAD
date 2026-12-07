# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface-quality analysis (IA-A-12) through PREP.ANALYZE, headless.

Every expected value is closed-form, not read back from the kernel:

  * curvature: a cylinder's tightest radius is its radius, a sphere's its
    radius, a box has none;
  * draft: a cone frustum's side sits atan((r1 - r2) / h) off the pull; a box
    has two capped faces at +/-90 and four vertical walls at 0;
  * deviation: a sphere against a concentric one 0.5 mm larger is 0.5 mm
    everywhere; a shape against itself is 0.

The analysis must not touch the document: object count and revision checked.

Run:  foamcadcmd Test/surface_quality_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


doc = FoamApp.newDocument("surfq")
graph = RevisionGraph(root_actor="user")
facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                journal=OperationJournal(), document=doc)
register_prep(facade)


def run(**params):
    _n[0] += 1
    return facade.execute(Command(
        command_id="PREP.ANALYZE", actor=Actor.USER, source=Source.API,
        expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
        idempotency_key=f"surfq-{_n[0]}", params=params))


def add(name, shape) -> str:
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj.Name


def artifact(result, kind) -> dict:
    return next((a.payload for a in result.artifacts if a.kind == kind), {})


def curvature(cyl, sphere, box) -> None:
    print("\ncurvature")
    for name, want in ((cyl, 10.0), (sphere, 5.0)):
        r = run(target=name, surface_quality=["curvature"], samples=6)
        got = artifact(r, "curvature")
        check(f"{name}: tightest radius {want} mm", r.succeeded and got.get("min_radius_mm") is not None
              and abs(got["min_radius_mm"] - want) < 1e-6, f"{got.get('min_radius_mm')} {r.message[:80]}")
    r = run(target=box, surface_quality=["curvature"])
    got = artifact(r, "curvature")
    check("box: no curvature anywhere", r.succeeded and got.get("min_radius_mm") is None
          and len(got.get("faces", [])) == 6, str(got.get("min_radius_mm")))


def draft(cone, box) -> None:
    print("\ndraft against +Z")
    side = math.degrees(math.atan((20.0 - 10.0) / 30.0))
    r = run(target=cone, surface_quality=["draft"], pull_direction=(0, 0, 1))
    got = artifact(r, "draft")
    faces = {f["face"]: f for f in got.get("faces", [])}
    lateral = next((f for f in faces.values() if 0 < f["min_deg"] < 89), None)
    check("frustum side at atan((r1-r2)/h)", lateral is not None
          and abs(lateral["min_deg"] - side) < 1e-6 and abs(lateral["max_deg"] - side) < 1e-6,
          f"{lateral} vs {side:.6f}")
    check("frustum: side and top positive, bottom negative",
          len(got.get("positive", [])) == 2 and len(got.get("negative", [])) == 1
          and not got.get("insufficient"), f"{got.get('positive')} / {got.get('negative')}")
    steep = run(target=cone, surface_quality=["draft"], pull_direction=(0, 0, 1),
                min_draft=Quantity(20, "deg"))
    check("min_draft 20 deg: the 18.4 deg side is insufficient",
          len(artifact(steep, "draft").get("insufficient", [])) == 1,
          str(artifact(steep, "draft").get("insufficient")))
    r = run(target=box, surface_quality=["draft"], pull_direction=(0, 0, 2))
    got = artifact(r, "draft")
    check("box: 4 vertical walls insufficient, top +, bottom -",
          (len(got.get("insufficient", [])), len(got.get("positive", [])), len(got.get("negative", [])))
          == (4, 1, 1), str({k: got.get(k) for k in ("positive", "negative", "insufficient")}))
    bad = run(target=box, surface_quality=["draft"])
    check("draft without pull_direction refused", not bad.succeeded, bad.message[:100])


def deviation(sphere, bigger, box) -> None:
    print("\ndeviation")
    r = run(target=sphere, surface_quality=["deviation"], reference=bigger)
    got = artifact(r, "deviation")
    check("sphere vs concentric +0.5 mm: 0.5 everywhere",
          r.succeeded and abs(got.get("max_mm", 0) - 0.5) < 1e-6 and abs(got.get("mean_mm", 0) - 0.5) < 1e-6,
          f"{got.get('max_mm')} / {got.get('mean_mm')} over {got.get('samples')} {r.message[:80]}")
    r = run(target=box, surface_quality=["deviation"], reference=box)
    check("a shape against itself: 0", abs(artifact(r, "deviation").get("max_mm", 1)) < 1e-9,
          str(artifact(r, "deviation").get("max_mm")))
    bad = run(target=box, surface_quality=["deviation"])
    check("deviation without reference refused", not bad.succeeded, bad.message[:100])
    bad = run(target=box, surface_quality=["waviness"])
    check("unknown analysis refused", not bad.succeeded, bad.message[:100])


def main() -> int:
    cyl = add("Cyl", Part.makeCylinder(10, 30))
    sphere = add("Sphere", Part.makeSphere(5))
    bigger = add("Bigger", Part.makeSphere(5.5))
    box = add("Box", Part.makeBox(10, 20, 30))
    cone = add("Frustum", Part.makeCone(20, 10, 30))
    before = (len(doc.Objects), [o.Shape.hashCode() for o in doc.Objects])
    for step, args in ((curvature, (cyl, sphere, box)), (draft, (cone, box)),
                       (deviation, (sphere, bigger, box))):
        try:
            step(*args)
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} raised", False, repr(exc))
    after = (len(doc.Objects), [o.Shape.hashCode() for o in doc.Objects])
    check("read-only: no object added or reshaped", before == after)
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
