"""Headless native check: BUG-3630 (PLAN-026 R831), Pull's Round radius resizes Schenkel's drafted corner round.

A copy of Schenkel.stp (data/examples, 409 faces) is loaded into a document; DIRECT.PULL.EDGE_ROUND (what Pull's
Round radius commits) on Face318, the r8 drafted round between two drafted walls with an r1.5 rim blend to the top,
resizes it to 7, 9 and 10 mm. Each result is one valid solid in one undo step whose round reads the new radius, is
still tangent to both walls and ends in an r1.5 toroidal rim blend that runs on into both walls' rim blends (neither
sharp nor stepped), with a sane face count and the material change of the web between the two rounds.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import drafted_round as dr  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    fixture = HERE.parents[2] / "data" / "examples" / "Schenkel.stp"
    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug3630-"))
    path = folder / "Schenkel.stp"
    shutil.copy(str(fixture), str(path))
    shape = Part.Shape()
    shape.read(str(path))
    solid = shape.Solids[0]
    check("the Schenkel copy loads as one solid of 409 faces (%d)" % len(solid.Faces), len(solid.Faces) == 409)
    found = dr.recognise(solid, solid.Faces[317])
    check("Face318 is a drafted round of r8 with one r1.5 rim blend",
          found is not None and abs(found.radius - 8.0) < 1e-9
          and sorted(round(e.radius, 9) for e in found.ends) == [0.0, 1.5])
    for radius in (7.0, 9.0, 10.0):
        doc = FoamApp.newDocument("Bug3630R%d" % radius)
        try:
            doc.UndoMode = 1
            doc.addObject("Part::Feature", "Schenkel").Shape = solid.copy()
            doc.recompute()
            facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
            register_direct(facade)
            undo = doc.UndoCount
            result = facade.execute(Command("DIRECT.PULL.EDGE_ROUND", Actor.USER, Source.API, facade.head,
                                            "bug3630-%d" % radius,
                                            {"base": "Schenkel", "faces": [318], "radius": Quantity(radius, "mm")}))
            check("R%g: DIRECT.PULL.EDGE_ROUND on Face318 succeeds (%s)" % (radius, result.message),
                  result.succeeded)
            if not result.succeeded:
                continue
            made = [o for o in doc.Objects if o.Name != "Schenkel" and getattr(o, "Shape", None) is not None
                    and o.Shape.Solids]
            check("R%g: one edit object (%d)" % (radius, len(made)), len(made) == 1)
            after = made[-1].Shape
            check("R%g: one valid solid" % radius, after.isValid() and len(after.Solids) == 1)
            check("R%g: one undo step (%d -> %d)" % (radius, undo, doc.UndoCount), doc.UndoCount == undo + 1)
            rounds = [(i, f) for i, f in enumerate(after.Faces, 1) if type(f.Surface).__name__ == "Cone"
                      and abs(f.Surface.Radius - radius) < 1e-9]
            again = [dr.recognise(after.Solids[0], f) for _i, f in rounds]
            again = [g for g in again if g is not None]
            check("R%g: a drafted round of r%g between the two walls (Face%s)"
                  % (radius, radius, ",".join(str(i) for i, _f in rounds)), len(again) == 1)
            if again:
                rims = [e for e in again[0].ends if e.blend is not None]
                check("R%g: its rim blend is rebuilt, toroidal r1.5, running on into both wall rim blends" % radius,
                      len(rims) == 1 and type(rims[0].blend.Surface).__name__ == "Toroid"
                      and abs(rims[0].radius - 1.5) < 1e-9 and len(rims[0].rim) == 2)
            if again and radius == 9.0:
                # the r9 round covers the mouth of the wall's notch; it is still a drafted round and pulls back to r8
                back = dr.resize(after.Solids[0], again[0].face, 8.0, "the r9 round")
                check("R9 -> R8: valid, the original volume (%.3f)" % (back.Volume - solid.Volume),
                      back.isValid() and abs(back.Volume - solid.Volume) < 0.05)
            check("R%g: face count %d is sane (409 less the refined hole halves)" % (radius, len(after.Faces)),
                  390 <= len(after.Faces) <= 410)
            # a concave corner turning 135 deg: the web r^2 (tan(t/2) - t/2) per mm grows with the round, 10 mm high
            expected = 1.2361 * (radius ** 2 - 64.0) * 10.0
            change = after.Volume - solid.Volume
            check("R%g: volume change %.3f is the web change %.3f" % (radius, change, expected),
                  abs(change - expected) < 0.05 * abs(expected) + 5.0)
        finally:
            FoamApp.closeDocument(doc.Name)
    shutil.rmtree(str(folder), ignore_errors=True)
    print(f"bug3630_drafted_round_resize_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
