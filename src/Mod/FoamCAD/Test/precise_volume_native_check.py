"""Headless native check: CAD.MEASURE volume on freeform solids (BUG-133).

`Shape.Volume` integrates at a fixed number of points per face, which is off
on B-spline faces with many knots; on a thin skin that becomes several
percent. CAD.MEASURE now integrates adaptively where a face is freeform. The
check confirms:

- Part exposes `preciseVolume`, and it is exact on a box;
- CAD.MEASURE of a NURBS sphere is within 1e-5 of 4/3 pi r^3, where the
  fixed-order integral is not;
- CAD.MEASURE of a box is still exact (analytic faces take the fast path);
- CAD.MEASURE of a solid with offset-surface faces, where OCCT's adaptive
  integration is itself wrong, agrees with a fine tessellation (the faces are
  converted to NURBS first);
- on a copy of the 911 benchmark, the thin closed skin measures within 0.1 %
  of its tessellated volume (51.10e6 mm^3), where Shape.Volume reads ~5 % off;
- on a copy of the airliner benchmark, the Fus_Tail closed inward skin
  (CAD.SHELL inward 0.1 mm, face 18 open) measures within 0.1 % of
  t x (outer + inner shell area) / 2, where converting it to NURBS as the
  document holds it read 703 mm^3 for ~2502 (BUG-216). The area form has no
  cancellation; a tessellated volume of a 0.1 mm wall scatters by 0.4 %.
"""

from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import MeshPart  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

BENCHMARK = next((p / "Plan/artifacts/porsche911-benchmark-20260930/output/P911_normalized.FCStd"
                  for p in HERE.parents if (p / "Plan").is_dir()), Path("P911_normalized.FCStd"))
AIRLINER = next((p / "Plan/artifacts/airliner-benchmark-20260930/output/FoamCAD_Airliner_Benchmark.FCStd"
                 for p in HERE.parents if (p / "Plan").is_dir()), Path("FoamCAD_Airliner_Benchmark.FCStd"))
SKIN_MESH_VOLUME = 51.10e6  # equal-deflection tessellation, sm06_reloft/meshvol911.json

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def measure(doc, name):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    result = facade.execute(Command("CAD.MEASURE", Actor.USER, Source.API, facade.head,
                                    uuid4().hex, {"target": name}))
    found = [a.payload for a in result.artifacts if a.kind == "measurement"]
    return found[0]["volume_mm3"] if result.succeeded and found else None


def main():
    check("Part exposes preciseVolume", hasattr(Part.Shape, "preciseVolume"))
    box = Part.makeBox(10, 20, 30)
    check("preciseVolume of a 10x20x30 box is 6000 (%r)" % (box.preciseVolume(),),
          abs(box.preciseVolume()[0] - 6000) < 1e-9)

    doc = FoamApp.newDocument("PreciseVolume")
    try:
        true = 4 / 3 * math.pi * 1000
        sphere = doc.addObject("Part::Feature", "Sphere")
        sphere.Shape = Part.makeSphere(10).toNurbs()
        doc.addObject("Part::Feature", "Box").Shape = box
        doc.recompute()
        got = measure(doc, "Sphere")
        check("NURBS sphere: CAD.MEASURE %.4f vs %.4f, Shape.Volume %.4f"
              % (got or 0, true, sphere.Shape.Volume),
              got is not None and abs(got - true) < 1e-5 * true
              and abs(sphere.Shape.Volume - true) > 1e-4 * true)
        got = measure(doc, "Box")
        check("box: CAD.MEASURE %r" % got, got is not None and abs(got - 6000) < 1e-9)

        def wave(y, amp):
            curve = Part.BSplineCurve()
            curve.interpolate([FoamApp.Vector(x, y, 20 + amp * math.sin(x / 15.0))
                               for x in range(0, 101, 5)])
            return curve.toShape()

        top = Part.makeRuledSurface(wave(0, 5), wave(60, 3)).Faces[0]
        body = Part.makeBox(100, 60, 40, FoamApp.Vector(0, 0, -10)).cut(
            top.extrude(FoamApp.Vector(0, 0, 40))).Solids[0]
        offset = doc.addObject("Part::Feature", "Offset")
        offset.Shape = body.makeOffsetShape(-2.0, 1e-3)
        doc.recompute()
        mesh = MeshPart.meshFromShape(Shape=offset.Shape, LinearDeflection=0.01,
                                      AngularDeflection=0.05).Volume
        raw = offset.Shape.preciseVolume(1e-6)[0]
        got = measure(doc, "Offset")
        check("offset surfaces: CAD.MEASURE %.3f vs mesh %.3f (raw adaptive %.3f)"
              % (got or 0, mesh, raw),
              got is not None and abs(got - mesh) < 2e-5 * mesh and abs(raw - mesh) > 1e-4 * mesh)
    finally:
        FoamApp.closeDocument(doc.Name)

    if not BENCHMARK.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % BENCHMARK, False)
    else:
        copy = Path(tempfile.mkdtemp()) / "P911_precise_volume.FCStd"
        shutil.copy(BENCHMARK, copy)
        doc = FoamApp.openDocument(str(copy))
        try:
            fast = doc.getObject("BODY_Skin_Closed").Shape.Volume
            got = measure(doc, "BODY_Skin_Closed")
            check("911 closed skin: CAD.MEASURE %.6g vs mesh %.6g (Shape.Volume %.6g)"
                  % (got or 0, SKIN_MESH_VOLUME, fast),
                  got is not None and abs(got - SKIN_MESH_VOLUME) < 1e-3 * SKIN_MESH_VOLUME)
        finally:
            FoamApp.closeDocument(doc.Name)
            shutil.rmtree(copy.parent, ignore_errors=True)

    if not AIRLINER.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % AIRLINER, False)
    else:
        copy = Path(tempfile.mkdtemp()) / "airliner_precise_volume.FCStd"
        shutil.copy(AIRLINER, copy)
        doc = FoamApp.openDocument(str(copy))
        try:
            facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
            register_all(facade)
            shelled = facade.execute(Command(
                "CAD.SHELL", Actor.USER, Source.API, facade.head, uuid4().hex,
                {"base": "Fus_Tail", "faces": [18], "thickness": Quantity(0.1, "mm"), "inward": True,
                 "name": "TailSkin"}))
            closed = doc.getObject("TailSkin_Closed")
            if not shelled.succeeded or closed is None:
                check("airliner tail skin: CAD.SHELL %s" % shelled.message[:200], False)
            else:
                wall = 0.1 * sum(shell.Area for shell in closed.Shape.Solids[0].Shells) / 2
                got = measure(doc, "TailSkin_Closed")
                check("airliner tail closed skin: CAD.MEASURE %.4f vs t x mean shell area %.4f (Shape.Volume %.4f)"
                      % (got or 0, wall, closed.Shape.Volume),
                      got is not None and abs(got - wall) < 1e-3 * wall)
        finally:
            FoamApp.closeDocument(doc.Name)
            shutil.rmtree(copy.parent, ignore_errors=True)

    print("PRECISE VOLUME: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
