"""Headless native check: the OffsetSurface -> B-spline swap before a STEP export (BUG-1842, BUG-671).

Run: FoamCADCmd Test/step_export_offset_native_check.py (rebuild first).

Real OCCT, not the stand-ins of test_w4_h11_exchange.py:
- a solid with Geom_OffsetSurface faces is made by thickening a B-spline sheet (makeThickness);
- inside _offset_surfaces_as_bsplines the object holds a valid B-spline copy and the owner is listed;
- afterwards the model's own shape is the original object, still valid, same volume, still OffsetSurface
  faces (the W3 in-place toNurbs() corrupted it: 17487 mm3 for 16987, then access violations);
- the swap is repeatable (a second pass gives the same result, no growing damage);
- a STEP written inside the swap reads back as a valid solid with the volume within 0.5 %;
- the old pattern (toNurbs() on the model's own shape) is reported, not asserted: it is the bad pattern.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.publish import handlers  # noqa: E402

passed = failed = 0
V = FoamApp.Vector


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def offsets(shape):
    return sum(1 for f in shape.Faces if type(f.Surface).__name__ == "OffsetSurface")


def volume(shape):
    return sum(s.Volume for s in shape.Solids)


def freeform_offset_solid():
    poles = [[V(x * 10, y * 10, 3.0 * ((x - 1.5) ** 2 + (y - 1.5) ** 2) / 4.5) for y in range(4)] for x in range(4)]
    surf = Part.BSplineSurface()
    surf.buildFromPolesMultsKnots([[(p.x, p.y, p.z) for p in row] for row in poles],
                                  [4, 4], [4, 4], [0, 1], [0, 1], False, False, 3, 3)
    sheet = surf.toShape()
    solid = sheet.makeOffsetShape(2.0, 1e-4, fill=True)
    if not solid.Solids:
        solid = Part.makeSolid(solid)
    return solid


def main():
    doc = FoamApp.newDocument("OffsetSwap")
    try:
        obj = doc.addObject("Part::Feature", "Dash")
        obj.Shape = freeform_offset_solid()
        doc.recompute()
        original = obj.Shape
        v0 = volume(original)
        check("scene: a valid solid with OffsetSurface faces (%d faces, %.1f mm3)" % (offsets(original), v0),
              original.isValid() and offsets(original) > 0)

        for round_ in (1, 2):
            with handlers._offset_surfaces_as_bsplines([obj]) as converted:
                during = obj.Shape
                check("pass %d: the owner is listed and the swapped shape is valid B-spline (%s)" % (round_, converted),
                      converted == ["Dash"] and during.isValid() and offsets(during) == 0)
                if round_ == 1:
                    path = str(Path(tempfile.gettempdir()) / "foamcad_offset_swap.step")
                    Part.export([obj], path) if hasattr(Part, "export") else during.exportStep(path)
                    back = Part.read(path)
                    vb = volume(back)
                    check("the STEP reads back as a valid solid, volume %.1f vs %.1f (<= 0.5 %%)" % (vb, v0),
                          back.isValid() and len(back.Solids) >= 1 and abs(vb - v0) <= 5e-3 * v0)
            after = obj.Shape
            check("pass %d: the model's shape is the original, valid, same volume (%.3f), offset faces kept"
                  % (round_, volume(after)),
                  after.isSame(original) and after.isValid() and abs(volume(after) - v0) < 1e-6 * v0
                  and offsets(after) == offsets(original))

        bad = original.copy()
        try:
            bad.toNurbs()
            print("  info: in-place toNurbs() on a copy -> valid=%s volume=%.1f (the pattern the swap avoids)"
                  % (bad.isValid(), volume(bad)), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("  info: in-place toNurbs() raised %s (the pattern the swap avoids)" % exc, flush=True)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("STEP OFFSET SWAP: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
