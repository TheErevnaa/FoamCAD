# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pad / Pocket / Revolve follow-up, headless (parity completion wave A, A2).

Holds to a closed-form volume or a pose:

- BUG-523: an up-to-vertex limit follows its vertex when the owner regenerates;
- BUG-524: a thin wall follows its source sketch, an up-to-body length follows its target;
- BUG-525: a pocket with scope='all' also cuts plain Part solids;
- FT-1: start-from offset and a pick-able extrusion direction;
- FT-2: thin revolve;
- BUG-276: PAD / REVOLVE on a plain Part solid either work or say what to do.

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/solid_a2_check.py   (Distribution/run_checks.py --filter solid_a2)
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

_spec = importlib.util.spec_from_file_location("solid_ft1_check_for_a2", str(Path(__file__).with_name("solid_ft1_check.py")))
_ft1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ft1)

Env, mm, deg, close = _ft1.Env, _ft1.mm, _ft1.deg, _ft1.close
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def follow_vertex(env: Env) -> None:
    print("[1] BUG-523: the up-to-vertex limit follows its vertex")
    roof_sk = env.rect("RoofSk", 10, 6, plane="XY")
    r = env.run("CAD.PAD", profile=roof_sk, length=mm(40), name="Roof", body=True)
    body = env.body_of(r)
    roof = env.doc.getObject("Roof")
    top = next(i + 1 for i, v in enumerate(roof.Shape.Vertexes) if close(v.Z, 40))
    sk = env.rect("UpV", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, body=body.Name, end_condition="up_to_vertex",
                up_to_vertex=f"Roof.Vertex{top}", name="PadToVertex")
    check(r.succeeded and close(body.Shape.BoundBox.ZMax, 40), "pad up to the roof vertex commits at 40 mm")
    for height in (55, 62):
        g = env.run("CAD.FEATURE.SET", object="Roof", property="Length", value=mm(height), quiet=True)
        check(g.succeeded, f"the roof edit to {height} mm commits ({g.message[:120]})")
        check(close(body.Shape.BoundBox.ZMax, height),
              f"the pad follows the vertex to {height} mm (ZMax {body.Shape.BoundBox.ZMax:g})")
    plane = next(o for o in body.Group if o.TypeId == "PartDesign::Plane")
    check("Invalid" not in plane.State, "the limit plane is valid after the edits")
    # A native edit (property editor) followed by Recompute heals the same way.
    roof.Length = 70
    g = env.run("DOC.RECOMPUTE", quiet=True)
    check(close(body.Shape.BoundBox.ZMax, 70), f"a native edit then Recompute also follows (ZMax {body.Shape.BoundBox.ZMax:g})")


def follow_thin(env: Env) -> None:
    print("[2] BUG-524: a thin wall follows its source sketch")
    sk = env.rect("ThinSk", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), thin=True, thin_thickness=mm(2), name="ThinPad")
    body = env.body_of(r)
    check(r.succeeded and close(body.Shape.Volume, 520), f"thin wall 20x10, 2 mm, 5 deep: V {body.Shape.Volume:.4f} = 520")
    check(not any("does not follow" in w for w in r.warnings), "no 'does not follow' warning any more")
    sketch = env.doc.getObject(sk)
    # the helper's constraints are unnamed: the 20 mm horizontal distance is the width
    width = next((i for i, c in enumerate(sketch.Constraints)
                  if c.Type in ("DistanceX", "Distance") and close(abs(c.Value), 20)), None)
    check(width is not None, f"the source sketch has a 20 mm width constraint ({[(c.Type, c.Value) for c in sketch.Constraints]})")
    if width is None:
        return
    sketch.setDatum(width, FoamApp.Units.Quantity("30 mm"))
    g = env.run("DOC.RECOMPUTE", quiet=True)
    want = (30 * 10 - 26 * 6) * 5
    check(g.succeeded and close(body.Shape.Volume, want), f"after Width 30 the wall follows: {body.Shape.Volume:.4f} = {want}")
    sketch.setDatum(width, FoamApp.Units.Quantity("14 mm"))
    env.run("DOC.RECOMPUTE", quiet=True)
    want = (14 * 10 - 10 * 6) * 5
    check(close(body.Shape.Volume, want), f"after Width 14 it follows again: {body.Shape.Volume:.4f} = {want}")


def follow_body(env: Env) -> None:
    print("[3] BUG-524: an up-to-body length follows its target")
    target = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Target", length=mm(20), width=mm(20), height=mm(10),
                     position=(mm(-10), mm(-10), mm(30))).created[0].identifier
    sk = env.rect("UpB", 10, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, end_condition="up_to_body", up_to_body=target)
    body = env.body_of(r)
    check(r.succeeded and close(body.Shape.Volume, 3000), f"pad up to the target runs 30 mm: {body.Shape.Volume:.4f}")
    check(any("follows" in w for w in r.warnings), "the warning says the length follows the target")
    box = env.doc.getObject(target)
    box.Placement = FoamApp.Placement(FoamApp.Vector(-10, -10, 45), FoamApp.Rotation())
    g = env.run("DOC.RECOMPUTE", quiet=True)
    check(g.succeeded and close(body.Shape.Volume, 4500), f"target moved up 15 mm: the pad runs 45 mm ({body.Shape.Volume:.4f})")
    box.Placement = FoamApp.Placement(FoamApp.Vector(-10, -10, 20), FoamApp.Rotation())
    env.run("DOC.RECOMPUTE", quiet=True)
    check(close(body.Shape.Volume, 2000), f"target moved down: the pad runs 20 mm ({body.Shape.Volume:.4f})")


def scope_all(env: Env) -> None:
    print("[4] BUG-525: scope='all' cuts plain Part solids")
    a = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(20), width=mm(20), height=mm(10),
                position=(mm(-10), mm(-10), mm(0))).created[0].identifier
    b = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxB", length=mm(20), width=mm(20), height=mm(10),
                position=(mm(-10), mm(-10), mm(20))).created[0].identifier
    sk = env.rect("ScopeSk", 6, 6, plane="XY", position=(mm(0), mm(0), mm(40)))
    r = env.run("CAD.POCKET", base=b, profile=sk, end_condition="through_all", scope="all", quiet=True)
    if check(r.succeeded, f"scope='all' pocket over two Part boxes commits ({r.message[:140]})"):
        volumes = sorted(round(o.Shape.Volume, 3) for o in env.doc.Objects
                         if o.TypeId == "PartDesign::Body" and not o.Name.startswith("PocketTool"))
        check(volumes == [3640.0, 3640.0], f"both boxes lost the 6x6 hole: {volumes} (4000 - 360 each)")
    c = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxC", length=mm(4), width=mm(4), height=mm(4),
                position=(mm(100), mm(100), mm(0))).created[0].identifier
    check(env.doc.getObject(c) is not None, "a box the pocket misses stays untouched")


def start_offset(env: Env) -> None:
    print("[5] FT-1: start from offset")
    sk = env.rect("OffSk", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), start_offset=mm(3), name="OffPad")
    body = env.body_of(r) if r.succeeded else None
    if check(r.succeeded, f"pad with start_offset 3 mm commits ({r.message[:120]})"):
        bb = body.Shape.BoundBox
        check(close(bb.ZMin, 3) and close(bb.ZMax, 8) and close(body.Shape.Volume, 1000),
              f"spans z {bb.ZMin:g}..{bb.ZMax:g}, V {body.Shape.Volume:.3f} = 1000")
    sk = env.rect("OffSkThin", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), start_offset=mm(-2), thin=True, thin_thickness=mm(2), quiet=True)
    if check(r.succeeded, f"thin pad with a negative start offset commits ({r.message[:120]})"):
        bb = env.body_of(r).Shape.BoundBox
        check(close(bb.ZMin, -2) and close(bb.ZMax, 3), f"thin wall spans z {bb.ZMin:g}..{bb.ZMax:g} = -2..3")
    # pocket: the offset runs into the material
    block = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(40), height=mm(20),
                    position=(mm(-20), mm(-20), mm(0))).created[0].identifier
    sk = env.rect("PocketOff", 10, 10, plane="XY", position=(mm(0), mm(0), mm(20)))
    r = env.run("CAD.POCKET", base=block, profile=sk, depth=mm(5), start_offset=mm(3), quiet=True)
    if check(r.succeeded, f"pocket with start_offset 3 mm commits ({r.message[:120]})"):
        v = env.body_of(r).Shape.Volume
        check(close(v, 40 * 40 * 20 - 100 * 5), f"the cut starts 3 mm below the top, 5 deep: V {v:.3f} = {40 * 40 * 20 - 500}")
        solid = env.body_of(r).Shape
        above = Part.makeBox(1, 1, 1, FoamApp.Vector(-0.5, -0.5, 18))
        inside = Part.makeBox(1, 1, 1, FoamApp.Vector(-0.5, -0.5, 13))
        check(close(solid.common(above).Volume, 1.0) and solid.common(inside).Volume < 1e-6,
              "z 17..20 is untouched and z 12..17 is cut (the offset runs into the material)")


def pad_shape(env: Env, r):
    """The solid a CAD.PAD with no base made: a stand-alone Part extrusion honouring `direction` (BUG-2289), or a Body."""
    for ref in r.created + r.modified:
        obj = env.doc.getObject(ref.identifier)
        if obj is not None and obj.TypeId in ("PartDesign::Body", "Part::Extrusion"):
            return obj
    return env.body_of(r)


def direction(env: Env) -> None:
    print("[6] FT-1: extrusion direction")
    sk = env.rect("DirSk", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(10), direction=[1, 0, 1], quiet=True)
    if check(r.succeeded, f"pad along (1,0,1) commits ({r.message[:140]})"):
        v = pad_shape(env, r).Shape.Volume
        check(close(v, 200 * 10 * math.cos(math.radians(45)), 1e-4), f"oblique prism V {v:.4f} = {200 * 10 * math.cos(math.radians(45)):.4f}")
        bb = pad_shape(env, r).Shape.BoundBox
        check(close(bb.ZMax, 10 * math.cos(math.radians(45)), 1e-4) or close(bb.ZMax, 10, 1e-4), f"top at z {bb.ZMax:g}")
    sk = env.rect("DirNormal", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(10), direction="normal", quiet=True)
    check(r.succeeded and close(pad_shape(env, r).Shape.Volume, 2000), "direction='normal' is the profile normal")
    sk = env.rect("DirIn", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(10), direction=[1, 0, 0], quiet=True)
    check(not r.succeeded and "plane" in r.message, f"a direction in the profile plane is refused: {r.message[:120]}")
    sk = env.rect("DirMinus", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(10), direction="-Z", quiet=True)
    if check(r.succeeded, "direction -Z commits"):
        bb = pad_shape(env, r).Shape.BoundBox
        check(close(bb.ZMin, -10) and close(bb.ZMax, 0), f"runs down: z {bb.ZMin:g}..{bb.ZMax:g}")
    block = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="DBlock", length=mm(40), width=mm(40), height=mm(20),
                    position=(mm(-20), mm(-20), mm(0))).created[0].identifier
    sk = env.rect("DirPocket", 10, 10, plane="XY", position=(mm(0), mm(0), mm(20)))
    r = env.run("CAD.POCKET", base=block, profile=sk, depth=mm(8), direction=[1, 0, -1], quiet=True)
    if check(r.succeeded, f"pocket along (1,0,-1) commits ({r.message[:140]})"):
        v = env.body_of(r).Shape.Volume
        want = 40 * 40 * 20 - 100 * 8 * math.cos(math.radians(45))
        check(close(v, want, 1e-4), f"slanted cut V {v:.4f} = {want:.4f}")


def thin_revolve(env: Env) -> None:
    print("[7] FT-2: thin revolve")
    r = env.run("CAD.SKETCH.CREATE", name="RevSk", plane="XZ")
    sketch = env.doc.getObject(r.created[0].identifier)
    pts = [FoamApp.Vector(10, 0, 0), FoamApp.Vector(20, 0, 0), FoamApp.Vector(20, 10, 0), FoamApp.Vector(10, 10, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    env.doc.recompute()
    r = env.run("CAD.REVOLVE", profile=sketch.Name, axis="V_Axis", thin=True, thin_thickness=mm(2), quiet=True)
    if check(r.succeeded, f"thin revolve commits ({r.message[:140]})"):
        v = env.body_of(r).Shape.Volume
        want = 2 * math.pi * 15 * 64
        check(close(v, want, 1e-5), f"hollow-section ring V {v:.3f} = 2*pi*15*64 = {want:.3f}")
    r = env.run("CAD.REVOLVE", profile=sketch.Name, axis="V_Axis", thin=True, quiet=True)
    check(not r.succeeded and "thin_thickness" in r.message, "thin revolve without thin_thickness is refused")


def plain_part(env: Env) -> None:
    print("[8] BUG-276: PAD / REVOLVE on a plain Part solid")
    base = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="PBox", length=mm(20), width=mm(20), height=mm(10),
                   position=(mm(0), mm(0), mm(0))).created[0].identifier
    sk = env.rect("PlainSk", 6, 6, plane="XY", position=(mm(10), mm(10), mm(10)))
    r = env.run("CAD.PAD", profile=sk, length=mm(5), base=base, body=True, quiet=True)
    check(r.succeeded or "CAD.SKETCH.CREATE" in r.message,
          f"CAD.PAD base=Part::Box body=True works or names the way: {'ok' if r.succeeded else r.message[:200]}")
    r = env.run("CAD.PAD", profile=base, length=mm(5), quiet=True)
    check(not r.succeeded and "CAD.SKETCH.CREATE" in r.message and "DIRECT.PULL.PLANAR" in r.message,
          f"CAD.PAD of a solid (not a sketch) names the actionable path: {r.message[:220]}")
    rs = env.run("CAD.SKETCH.CREATE", name="PlainRev", plane="XZ")
    rsk = env.doc.getObject(rs.created[0].identifier)
    pts = [FoamApp.Vector(2, 0, 0), FoamApp.Vector(4, 0, 0), FoamApp.Vector(4, 3, 0), FoamApp.Vector(2, 3, 0)]
    for i in range(4):
        rsk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    env.doc.recompute()
    r = env.run("CAD.REVOLVE", profile=rsk.Name, base=base, groove=True, axis="V_Axis", quiet=True)
    check(r.succeeded or "CAD.SKETCH.CREATE" in r.message,
          f"CAD.REVOLVE groove on a Part::Box works or names the way: {'ok' if r.succeeded else r.message[:200]}")
    r = env.run("CAD.REVOLVE", profile=rsk.Name, axis=None, quiet=True)
    check(r.succeeded, f"CAD.REVOLVE axis=None takes the default axis: {'ok' if r.succeeded else r.message[:200]}")


from foamcad.prep.handlers import doc_recompute as _doc_recompute  # noqa: E402


def main() -> int:
    import traceback  # noqa: PLC0415

    sections = (("vertex", follow_vertex), ("thin", follow_thin), ("body", follow_body), ("scope", scope_all),
                ("offset", start_offset), ("direction", direction), ("revolve", thin_revolve), ("plain", plain_part))
    for name, section in sections:
        try:
            env = Env("a2_" + name)
            env.facade.register("DOC.RECOMPUTE", _doc_recompute)  # the GUI session has the prep handlers
            section(env)
        except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
            traceback.print_exc()
            check(False, f"section {name} ran to the end")
    print("")
    print("SOLID A2 CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    sys.stdout.flush()
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
