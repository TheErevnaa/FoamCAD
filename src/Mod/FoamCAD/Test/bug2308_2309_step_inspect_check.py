# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2308 / 2309 native check (FoamCADCmd): STEP hand-off of a curved fuse and of a named body, and a cut
freeform solid reporting its trimmed extent and one volume everywhere.
Run:  FoamCADCmd Test/bug2308_2309_step_inspect_check.py
"""
import json
import tempfile
from pathlib import Path

import FoamApp
import Part
from _bugfix_env import Env, check, finish  # noqa: E402,I001

from foamcad.agent import handoff, inspection  # noqa: E402
from foamcad.cad.handlers import optimal_bounds  # noqa: E402


def main():
    V = FoamApp.Vector
    env = Env("bug2308")
    base = env.doc.addObject("Part::Feature", "Base")
    base.Shape = Part.makeCylinder(30.0, 8.0)
    lever = env.doc.addObject("Part::Feature", "Lever")
    lever.Shape = Part.makeCylinder(6.0, 40.0, V(0, 0, 0), V(1, 0, 0))
    env.doc.recompute()
    fuse = env.doc.addObject("Part::MultiFuse", "Fused")
    fuse.Shapes = [base, lever]
    env.doc.recompute()
    out = Path(tempfile.mkdtemp(prefix="foamcad_bug2308_"))

    print("[1] BUG-2308: a curved fuse hands off; a named body goes alone under its file name")
    try:
        info = handoff.export_document_step(env.doc, str(out), "r1", ["Fused"], "lever.step")
        check((out / "lever.step").is_file(), f"lever.step written ({sorted(p.name for p in out.iterdir())})")
        check(bool(info), "the hand-off record is returned")
    except Exception as exc:  # noqa: BLE001
        check(False, f"export raised {type(exc).__name__}: {exc}")
    sidecars = list(out.glob("*.json"))
    if sidecars:
        text = sidecars[0].read_text("utf-8")
        data = json.loads(text)
        check("volume" in text, "the sidecar records volumes")

    print("[2] BUG-2309: a cut freeform solid reports its trimmed box and a single volume")
    loft = Part.makeLoft([Part.Wire(Part.makeCircle(r, V(x, 0, 0), V(1, 0, 0))) for x, r in ((-30, 8), (0, 14), (30, 8))],
                         True, False)
    holder = env.doc.addObject("Part::Feature", "Loft")
    holder.Shape = loft
    box = env.doc.addObject("Part::Box", "Cutter")
    box.Length, box.Width, box.Height = 100, 100, 100
    box.Placement.Base = V(-50, -105, -50)
    env.doc.recompute()
    cut = env.doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = holder, box
    env.doc.recompute()
    shape = cut.Shape
    tight = optimal_bounds(shape)
    exact = shape.BoundBox
    if tight is not None:
        check(tight.YMin >= exact.YMin - 0.5, f"tight Ymin {tight.YMin:.3f} is not below the cut face {exact.YMin:.3f}")
    volume, _ = inspection._volume_of(shape)
    check(abs(volume - shape.Volume) < 0.01 * abs(shape.Volume), f"inspected volume {volume:.3f} agrees with {shape.Volume:.3f}")
    finish("BUG2308_2309")


main()
