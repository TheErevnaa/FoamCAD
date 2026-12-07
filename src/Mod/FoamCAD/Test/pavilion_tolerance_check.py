# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2473/2474: the pavilion's vents50 body (frozen with refine's 4.07e7 mm tolerances) repaired in place.

PREP.FIX_INEXACT_EDGES through the facade: the largest tolerance drops from 4.07e7 mm to what the geometry
needs, the two vertices refine left 300 mm and 56 m from their edges go back onto them, the body stays valid and
its volume matches the unrefined body (vents50.brep) within 1e-6. After the repair, plain Booleans and isInside
near Face4 behave, and Offset of Face4 by +/-5 mm commits without the tight copy (it is a no-op on the repaired
body). The source document is only read, never saved.

Run:  foamcadcmd Test/pavilion_tolerance_check.py
"""
import sys
import time
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, finish  # noqa: E402

SOURCES = [Path(r"N:\FoamCAD\Pavilion_Shell.FCStd")]
BREP = Path(r"N:\FoamCAD\Pavilion_Shell_vents50.brep")


def face4_probes(solid, label):
    face = solid.Faces[3]
    u0, u1, v0, v1 = face.ParameterRange
    wrong = 0
    for a, b in ((0.5, 0.5), (0.2, 0.3), (0.8, 0.7)):
        u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
        p, n = face.valueAt(u, v), face.normalAt(u, v)
        wrong += solid.isInside(p + n * 20, 1e-6, True) + (not solid.isInside(p - n * 20, 1e-6, True))
    p = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
    n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    box = Part.makeBox(400, 400, 400)
    box.translate(p - box.CenterOfMass + n * 100)
    common = solid.common(box).Volume
    fused, cut = solid.fuse(box), solid.cut(box)
    fuse_err = abs(fused.Volume - (solid.Volume + box.Volume - common))
    cut_err = abs(cut.Volume - (solid.Volume - common))
    return wrong, fused.isValid() and cut.isValid(), max(fuse_err, cut_err) / box.Volume


source = next((p for p in SOURCES if p.exists()), None)
if source is None:
    print("pavilion_tolerance_check: NOT RUN -- Pavilion_Shell.FCStd not found", flush=True)
    raise RuntimeError("fixture missing")
pavilion = FoamApp.openDocument(str(source))
frozen = pavilion.getObject("Pavilion_Shell_vents50").Shape.copy()
FoamApp.closeDocument(pavilion.Name)

env = Env("PavilionTolerance")
from foamcad.prep.handlers import register_all as register_prep  # noqa: E402
from foamcad.cad import tolerance_health as th  # noqa: E402
from foamcad.direct import stack  # noqa: E402
register_prep(env.facade)
base = env.doc.addObject("Part::Feature", "Vents50")
base.Shape = frozen
env.doc.recompute()

print("[1] the frozen body breaks the commit rule and its Booleans near Face4 go wrong")
before = frozen.getTolerance(1)
check(before > 1e7 and th.tolerance_fault(frozen) is not None, f"largest tolerance {before:.4g} mm: rule refuses it")
wrong, valid, err = face4_probes(frozen.Solids[0], "frozen")
check(wrong > 0 or not valid or err > 1e-3,
      f"un-repaired: {wrong} wrong isInside answers, Booleans valid {valid}, worst volume error {err:.3g} of the tool")

print("[2] PREP.FIX_INEXACT_EDGES repairs it")
started = time.perf_counter()
r = env.run("PREP.FIX_INEXACT_EDGES", target="Vents50")
took = time.perf_counter() - started
print("    timings:", {k: round(v, 1) for k, v in (getattr(r, "timings", None) or {}).items()}, flush=True)
if check(r.succeeded, f"committed in {took:.1f} s: {[w for w in r.warnings if 'largest tolerance' in w]}"):
    repaired = env.last(r).Shape
    after = repaired.getTolerance(1)
    check(after < 0.1, f"largest tolerance {before:.4g} mm -> {after:.4g} mm")
    check(repaired.isValid(), "the repaired body is valid")
    check(th.tolerance_fault(repaired) is None, "and keeps the commit rule")
    check(not th.faces_past_surface(repaired), "no face runs past the end of its surface")
    reference = Part.read(str(BREP)).Volume if BREP.exists() else frozen.Volume
    rel = abs(repaired.Volume - reference) / abs(reference)
    check(rel < 1e-6, f"volume {repaired.Volume:.10g} vs unrefined {reference:.10g}: {rel:.2e} (bound 1e-6)")

    print("[3] after the repair: isInside, fuse and cut near Face4; Offset of Face4 without the tight copy")
    solid = repaired.Solids[0]
    wrong, valid, err = face4_probes(solid, "repaired")
    check(wrong == 0 and valid and err < 1e-3,
          f"repaired: {wrong} wrong isInside answers, Booleans valid {valid}, worst volume error {err:.3g} of the tool")
    check(stack._tight_copy(solid) is solid, "the tight copy is a no-op on the repaired body")
    for distance in (5.0, -5.0):
        started = time.perf_counter()
        try:
            out = stack.compute_offset_face(repaired, ["Face4"], distance)
            check(out.isValid() and (out.Volume - solid.Volume) * distance > 0,
                  f"Offset Face4 {distance:+g} mm: valid, dV {out.Volume - solid.Volume:+.5g} "
                  f"({time.perf_counter() - started:.1f} s)")
        except stack.DirectEditError as exc:
            check(False, f"Offset Face4 {distance:+g} mm refused: {exc}")

finish("pavilion_tolerance_check")
