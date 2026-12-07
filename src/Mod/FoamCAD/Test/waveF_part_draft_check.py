# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-870: CAD.DRAFT on a plain Part solid is a Part-level, parametric feature (no Body), headless.

Run:  foamcadcmd Test/waveF_part_draft_check.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
import Part  # noqa: E402
from a7_env import Env, V, check, close, deg, finish  # noqa: E402

T = math.tan(math.radians(5))


def faces_with_normal(obj, nx, ny, nz):
    return [i for i, f in enumerate(obj.Shape.Faces, 1)
            if abs(f.normalAt(0, 0).x - nx) + abs(f.normalAt(0, 0).y - ny) + abs(f.normalAt(0, 0).z - nz) < 1e-9]


def sides(obj):
    return [i for i, f in enumerate(obj.Shape.Faces, 1) if abs(f.normalAt(0, 0).z) < 1e-9]


def analytic(angle_deg, side=40.0, height=20.0):
    t = math.tan(math.radians(angle_deg))
    return side * side * height - 2 * side * t * height ** 2 + 4 * t * t * height ** 3 / 3


print("[1] TopoShape.makeDraft binding")
box = Part.makeBox(40, 40, 20)
fs = [f for f in box.Faces if abs(f.normalAt(0, 0).z) < 1e-9]
check(hasattr(box, "makeDraft"), "Part.TopoShape has makeDraft")
if hasattr(box, "makeDraft"):
    d = box.makeDraft(fs, V(0, 0, 1), 5.0, V(0, 0, 0), V(0, 0, 1))
    check(d.isValid() and len(d.Solids) == 1, "drafted box is one valid solid")
    check(close(d.Volume, analytic(5.0), 1e-4), f"volume {d.Volume:.2f} = analytic {analytic(5.0):.2f}")
    try:
        box.makeDraft([box.Faces[0]], V(0, 0, 1), 95.0, V(0, 0, 0), V(0, 0, 1))
        check(False, "a 95 degree draft is refused")
    except Part.OCCError:
        check(True, "a 95 degree draft raises Part.OCCError")
    try:
        box.makeDraft(["Face1"], V(0, 0, 1), 5.0, V(0, 0, 0), V(0, 0, 1))
        check(False, "non-face list is refused")
    except Exception:  # noqa: BLE001
        check(True, "a non-face list is refused")

print("[2] CAD.DRAFT on a Part::Box: no Body, parametric Part feature")
env = Env("WaveFDraft")
env.box("Block", 40, 40, 20)
blk = env.doc.Block
bottom = faces_with_normal(blk, 0, 0, -1)[0]
r = env.run("CAD.DRAFT", base="Block", faces=sides(blk), neutral_face=bottom, angle=deg(5))
if check(r.succeeded, "four sides drafted about the bottom"):
    out = env.last(r)
    check(not [o for o in env.doc.Objects if o.TypeId == "PartDesign::Body"], "no PartDesign::Body was created")
    check(out.TypeId == "Part::FeaturePython", f"result is a Part feature ({out.TypeId})")
    check(out.Base is blk, "Base links the original solid")
    check(close(out.Shape.Volume, analytic(5.0), 1e-4), f"volume {out.Shape.Volume:.1f} = analytic {analytic(5.0):.1f}")
    out.Angle = 10.0
    env.doc.recompute()
    check(close(out.Shape.Volume, analytic(10.0), 1e-4), f"editing Angle regenerates: {out.Shape.Volume:.1f} = {analytic(10.0):.1f}")
    out.Angle = 5.0
    out.Reversed = True
    env.doc.recompute()
    t = T
    grow = 1600 * 20 + 160 * t * 200 + 4 * t * t * 8000 / 3
    check(close(out.Shape.Volume, grow, 1e-3), f"Reversed widens the part: {out.Shape.Volume:.1f} = {grow:.1f}")
    out.Reversed = False
    blk.Length = 60
    env.doc.recompute()
    check(out.Shape.BoundBox.XLength > 50, f"editing the base follows through ({out.Shape.BoundBox.XLength:.1f} mm)")

print("[3] a placed base stays in place")
env = Env("WaveFDraftPlaced")
env.box("Placed", 10, 10, 10, at=(50, 0, 800))
p = env.doc.Placed
r = env.run("CAD.DRAFT", base="Placed", faces=sides(p), neutral_face=faces_with_normal(p, 0, 0, -1)[0], angle=deg(5))
if check(r.succeeded, "draft on a placed base commits"):
    bb = env.last(r).Shape.BoundBox
    check(close(bb.ZMin, 800, 1e-9) and close(bb.XMax, 60, 1e-9), f"stays at the base: Z {bb.ZMin:.3f}, XMax {bb.XMax:.3f}")
    check(not [o for o in env.doc.Objects if o.TypeId == "PartDesign::Body"], "no Body for the placed base either")
finish("waveF_part_draft")
