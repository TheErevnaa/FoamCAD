"""Headless native check for ISSUE-35: a closed CAD.SHELL of the Porsche body.

Run with build/release/bin/FoamCADCmd.exe on this file. BODY_OML_Arched (two
fused lofts minus four wheel arches) is the body every whole-body Part::Offset
gives up on. The ladder must try Join=Intersection and Join=Arc, fall to the
boolean tree, and return a valid two-shell skin whose ShellThickness
CAD.FEATURE.SET can edit. The benchmark file is copied first; the Plan
artifact is never opened in place.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

SOURCE = Path(r"N:\FoamCAD\Plan\artifacts\porsche911-benchmark-20260930\scratch\pre_rb.FCStd")
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    if not SOURCE.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % SOURCE, False)
        return 1
    copy = os.path.join(tempfile.mkdtemp(prefix="foamcad-shell-"), "porsche.FCStd")
    shutil.copyfile(SOURCE, copy)
    doc = FoamApp.openDocument(copy)
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)

        def run(operation, key, **params):
            return facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head, idempotency_key=key, params=params))

        body = doc.getObject("BODY_OML_Arched")
        check("BODY_OML_Arched is in the benchmark file", body is not None)
        source_volume = body.Shape.Volume
        start = time.perf_counter()
        result = run("CAD.SHELL", "shell", base=body.Name, thickness=Quantity(2.0, "mm"),
                     name="Skin")
        took = time.perf_counter() - start
        print("[INFO] CAD.SHELL %.1f s: %s" % (took, result.message), flush=True)
        for warning in result.warnings:
            print("[INFO] warning: %s" % warning, flush=True)
        check("CAD.SHELL committed", result.succeeded)
        evidence = next((a.payload for a in result.artifacts if a.kind == "closed_shell"), {})
        print("[INFO] evidence: %s" % {k: v for k, v in evidence.items() if k != "offsets"},
              flush=True)
        check("both whole-body offsets were tried first",
              [f.split(": ")[0] for f in evidence.get("failed", [])]
              == ["Part::Offset Join=Intersection", "Part::Offset Join=Arc"])
        check("the boolean tree made the inner surface", evidence.get("method") == "boolean-tree")
        skin = doc.getObject("Skin")
        if skin is None:
            return 1
        shape = skin.Shape
        check("the skin is a valid solid with an outer and an inner shell",
              shape.isValid() and len(shape.Solids) == 1 and len(shape.Solids[0].Shells) == 2)
        wall = shape.Volume
        area = body.Shape.Area
        print("[INFO] body %.0f mm3, area %.0f mm2, skin %.0f mm3 (area x t = %.0f)"
              % (source_volume, area, wall, area * 2.0), flush=True)
        # Shape.Volume of this skin is not trustworthy (it reads ~2.6 x area x t
        # while point sampling finds ~1 x), so measure the wall by sampling.
        #
        # BUG-271: a surface-band oracle. Uniform points in the 5.9e9 mm3 body put
        # only ~28 of 3000 in the 2 mm wall, cost ~12000 isInside calls (88 % of
        # this check) and still left a +-19 % estimate. Points are now drawn
        # area-uniformly on the outer surface and moved inward by a depth
        # d ~ U(0, BAND): a correct wall of thickness t holds those with d < t, so
        # wall volume ~ area x BAND x hit fraction, from ~100x more hits per
        # classification. A hit whose nominal depth exceeds 1.5 t is measured
        # exactly (distToShape to the outer surface), so a concave region cannot
        # fake a too-deep wall point.
        import random
        import Part
        outer = body.Shape
        band, count = 6.0, 400
        random.seed(1)
        triangles = []  # (area, face, a, b, c, inward sign)
        for face in outer.Faces:
            verts, tris = face.tessellate(5.0)
            if not tris:
                continue
            sign = None
            for i, j, k in tris:
                a, b, c = verts[i], verts[j], verts[k]
                area_t = (b - a).cross(c - a).Length / 2.0
                if area_t <= 0.0:
                    continue
                if sign is None:
                    # One classification per face: normalAt follows the surface,
                    # not necessarily the solid's outward side.
                    centre = (a + b + c) * (1.0 / 3.0)
                    u, v = face.Surface.parameter(centre)
                    probe = face.valueAt(u, v) - face.normalAt(u, v) * 0.05
                    sign = 1.0 if outer.isInside(probe, 1e-6, True) else -1.0
                triangles.append((area_t, face, a, b, c, sign))
        total = sum(item[0] for item in triangles)
        points = []  # (point, nominal depth)
        while len(points) < count:
            pick = random.uniform(0.0, total)
            for item in triangles:
                pick -= item[0]
                if pick <= 0.0:
                    break
            _area, face, a, b, c, sign = item
            r1, r2 = random.random(), random.random()
            if r1 + r2 > 1.0:
                r1, r2 = 1.0 - r1, 1.0 - r2
            on = a + (b - a) * r1 + (c - a) * r2
            try:
                u, v = face.Surface.parameter(on)
                normal = face.normalAt(u, v)
                base = face.valueAt(u, v)
            except Exception:  # noqa: BLE001 - a singular point; draw another
                continue
            depth = random.uniform(0.0, band)
            points.append((base - normal * (sign * depth), depth))

        def sample(solid, thickness):
            hits = [(p, d) for p, d in points if solid.isInside(p, 1e-6, True)]
            deepest = max([d if d <= 1.5 * thickness else outer.distToShape(Part.Vertex(p))[0]
                           for p, d in hits] or [0.0])
            return hits, area * band * len(hits) / len(points), deepest

        hits, sampled, deepest = sample(shape.Solids[0], 2.0)
        print("[INFO] sampled wall %.0f mm3 (%d/%d band points), deepest wall point %.2f mm"
              % (sampled, len(hits), len(points), deepest), flush=True)
        check("sampled wall volume is about area x thickness (0.5..2x)",
              area * 2.0 * 0.5 <= sampled <= area * 2.0 * 2.0)
        check("no sampled wall point is deeper than 1.5 x thickness", deepest <= 3.0)
        check("ShellThickness records 2 mm", abs(skin.ShellThickness.Value - 2.0) < 1e-9)

        edit = run("CAD.FEATURE.SET", "edit", object="Skin", property="ShellThickness",
                   value=Quantity(3.0, "mm"))
        print("[INFO] FEATURE.SET: %s" % edit.message, flush=True)
        check("CAD.FEATURE.SET ShellThickness=3 committed", edit.succeeded)
        check("every operand offset follows the edit",
              all(abs(abs(float(getattr(o.Value, "Value", o.Value))) - 3.0) < 1e-9
                  for o in skin.ShellOffsets))
        thick_hits, thick_sampled, thick_deepest = sample(skin.Shape.Solids[0], 3.0)
        print("[INFO] 3 mm skin: valid %s, sampled wall %.0f mm3 (%d points), deepest %.2f mm"
              % (skin.Shape.isValid(), thick_sampled, len(thick_hits), thick_deepest),
              flush=True)
        check("the thicker skin is valid, holds more wall points and stays under 4.5 mm",
              skin.Shape.isValid() and len(thick_hits) > len(hits) and thick_deepest <= 4.5)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("CLOSED SHELL TREE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
