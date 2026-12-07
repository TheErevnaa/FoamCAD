# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4035 native check (FoamCADCmd): a stand-alone (body=False) profile feature of a sketch whose closed loops
overlap builds the union of the regions, one solid, as the Body path does.

Sketch: two circles r=5 at (0,0) and (6,0) (lens overlap); pad 4 mm.  Union area = 2*pi*25 - lens,
lens = 2*25*acos(0.6) - 3*8.  Disjoint, nested (annulus) and Pocket cases must stay as they are.
Run:  FoamCADCmd Test/bug4035_pad_overlap_check.py
"""
import math

import FoamApp
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

from foamcad.facade import Quantity  # noqa: E402

R = 5.0
LENS = 2 * R * R * math.acos(0.6) - 3.0 * 8.0
UNION = 2 * math.pi * R * R - LENS


def circles(doc, name, centres_radii):
    import Part
    sk = doc.addObject("Sketcher::SketchObject", name)
    for (x, y), r in centres_radii:
        sk.addGeometry(Part.Circle(FoamApp.Vector(x, y, 0), FoamApp.Vector(0, 0, 1), r), False)
    doc.recompute()
    return sk


def near(a, b, tol=1e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


def main():
    env = Env("bug4035")
    V = FoamApp.Vector
    overlap = [((0, 0), R), ((6, 0), R)]

    # 1. CAD.PAD body=False on overlapping loops: one solid, the union
    circles(env.doc, "Lens", overlap)
    r = env.run("CAD.PAD", profile="Lens", length=mm(4), body=False, name="PadPart")
    check(r.succeeded, f"CAD.PAD body=False on two overlapping circles: {r.message}")
    shape = env.obj("PadPart").Shape if r.succeeded else None
    vol = shape.Volume if shape is not None else float("nan")
    print(f"    PadPart volume {vol:.3f} mm3, solids {len(shape.Solids) if shape else '-'}", flush=True)
    check(shape is not None and near(vol, UNION * 4), f"body=False volume {vol:.3f} = union {UNION * 4:.3f}")
    check(shape is not None and len(shape.Solids) == 1 and shape.isValid(), "body=False gives one valid solid")
    check(env.obj("PadPart").TypeId == "Part::Extrusion", "the stand-alone Pad stays a Part::Extrusion")

    circles(env.doc, "Lens2", overlap)
    r = env.run("CAD.PAD", profile="Lens2", length=mm(4), body=True, name="PadBody")
    check(r.succeeded, f"CAD.PAD body=True on the same sketch: {r.message}")
    body_vol = env.obj("PadBody").Shape.Volume if r.succeeded else float("nan")
    check(near(vol, body_vol), f"body=False volume {vol:.3f} equals the Body result {body_vol:.3f}")

    # 1b. editing the length keeps the union (the merge is parametric, not a one-off)
    if shape is not None:
        env.obj("PadPart").LengthFwd = 6.0
        env.doc.recompute()
        s2 = env.obj("PadPart").Shape
        check(near(s2.Volume, UNION * 6) and len(s2.Solids) == 1,
              f"after LengthFwd=6 the pad is still one solid of {UNION * 6:.3f} ({s2.Volume:.3f})")
        env.obj("PadPart").LengthFwd = 4.0
        env.doc.recompute()

    # 2. disjoint loops: unchanged, two solids
    circles(env.doc, "Two", [((0, 30), R), ((20, 30), R)])
    r = env.run("CAD.PAD", profile="Two", length=mm(4), body=False, name="PadTwo")
    s = env.obj("PadTwo").Shape if r.succeeded else None
    check(s is not None and len(s.Solids) == 2 and near(s.Volume, 2 * math.pi * R * R * 4),
          f"disjoint circles still give two solids of {2 * math.pi * R * R * 4:.3f} "
          f"({s.Volume if s else float('nan'):.3f})")

    # 3. nested loops: unchanged, a tube
    circles(env.doc, "Ring", [((0, 60), R), ((0, 60), 2.0)])
    r = env.run("CAD.PAD", profile="Ring", length=mm(4), body=False, name="PadRing")
    s = env.obj("PadRing").Shape if r.succeeded else None
    check(s is not None and len(s.Solids) == 1 and near(s.Volume, math.pi * (R * R - 4.0) * 4),
          f"nested circles still give a tube of {math.pi * (R * R - 4.0) * 4:.3f} "
          f"({s.Volume if s else float('nan'):.3f})")

    # 4. DIRECT.PULL.SKETCH_REGION (no policy) delegates to CAD.PAD
    circles(env.doc, "Lens3", overlap)
    from foamcad.direct import register_all as register_direct
    register_direct(env.facade)
    r = env.run("DIRECT.PULL.SKETCH_REGION", base="Lens3", distance=mm(4), name="PullLens")
    s = env.obj("PullLens").Shape if r.succeeded and env.obj("PullLens") else None
    check(s is not None and len(s.Solids) == 1 and near(s.Volume, UNION * 4),
          f"sketch-region Pull (CAD.PAD delegation) is one solid of {UNION * 4:.3f} ({s.Volume if s else float('nan'):.3f}): "
          f"{r.message}")

    # 4b. the Pull tool's own path (a result policy, as the GUI sends) fuses its prisms already: unchanged
    circles(env.doc, "Lens4", overlap)
    before = {o.Name for o in env.doc.Objects}
    r = env.run("DIRECT.PULL.SKETCH_REGION", base="Lens4", distance=mm(4), result_policy="new_body")
    made = [o for o in env.doc.Objects if o.Name not in before and getattr(o, "Shape", None) is not None
            and o.Shape.Solids]
    s = made[-1].Shape if r.succeeded and made else None
    check(s is not None and len(s.Solids) == 1 and near(s.Volume, UNION * 4),
          f"sketch-region Pull result_policy=new_body is one solid of {UNION * 4:.3f} "
          f"({s.Volume if s else float('nan'):.3f}): {r.message}")

    # 5. CAD.POCKET body=False: a box minus the union of the loops
    box = env.doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 30.0, 30.0, 10.0
    box.Placement.Base = V(-10, -15, 0)
    env.doc.recompute()
    sk = circles(env.doc, "Cutter", overlap)
    sk.Placement.Base = V(0, 0, 10)
    env.doc.recompute()
    r = env.run("CAD.POCKET", base="Block", profile="Cutter", depth=mm(4), body=False, name="PocketPart")
    s = env.obj("PocketPart").Shape if r.succeeded else None
    want = 30 * 30 * 10 - UNION * 4
    check(s is not None and len(s.Solids) == 1 and s.isValid() and near(s.Volume, want),
          f"CAD.POCKET body=False removes the union: {want:.3f} ({s.Volume if s else float('nan'):.3f}): {r.message}")

    # 6. CAD.REVOLVE stand-alone: overlapping loops off the axis revolve to one solid of the union
    import Part
    rv = env.doc.addObject("Sketcher::SketchObject", "RevLens")
    rv.addGeometry(Part.Circle(V(20, 0, 0), V(0, 0, 1), R), False)
    rv.addGeometry(Part.Circle(V(26, 0, 0), V(0, 0, 1), R), False)
    env.doc.recompute()
    r = env.run("CAD.REVOLVE", profile="RevLens", axis="Y", angle=Quantity(90.0, "deg"), name="RevPart")
    s = env.obj("RevPart").Shape if r.succeeded else None
    # Pappus: area * centroid distance * angle; the union's centroid is at x = 23 by symmetry
    want = UNION * 23.0 * math.pi / 2
    check(s is not None and len(s.Solids) == 1 and s.isValid() and near(s.Volume, want),
          f"CAD.REVOLVE stand-alone on overlapping loops is one solid of {want:.3f} "
          f"({s.Volume if s else float('nan'):.3f}, solids {len(s.Solids) if s else '-'}): {r.message}")

    # 7. an XZ sketch: the pad runs along the sketch normal (-Y) as before, and matches the Body path
    import Sketcher  # noqa: F401
    for name, body in (("XzPart", False), ("XzBody", True)):
        xz = circles(env.doc, f"{name}Sk", overlap)
        xz.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        env.doc.recompute()
        r = env.run("CAD.PAD", profile=f"{name}Sk", length=mm(4), body=body, name=name)
        check(r.succeeded, f"XZ pad body={body}: {r.message}")
    a, b = env.obj("XzPart").Shape, env.obj("XzBody").Shape
    check(len(a.Solids) == 1 and near(a.Volume, b.Volume) and near(a.BoundBox.YMin, b.BoundBox.YMin)
          and near(a.BoundBox.YMax, b.BoundBox.YMax),
          f"XZ body=False matches the Body pad: {a.Volume:.3f} y[{a.BoundBox.YMin:g},{a.BoundBox.YMax:g}] vs "
          f"{b.Volume:.3f} y[{b.BoundBox.YMin:g},{b.BoundBox.YMax:g}]")

    # 8. editing the sketch follows it: move the second circle clear and the pad is two disjoint solids
    lens = env.obj("Lens")
    lens.moveGeometry(1, 3, V(30, 0, 0))
    env.doc.recompute()
    s = env.obj("PadPart").Shape
    check(len(s.Solids) == 2 and near(s.Volume, 2 * math.pi * R * R * 4),
          f"after moving a circle clear the pad follows: {len(s.Solids)} solids, {s.Volume:.3f}")
    lens.moveGeometry(1, 3, V(6, 0, 0))
    env.doc.recompute()

    # 9. save and reopen: the merged profile still rebuilds
    import os
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), "bug4035.FCStd")
    env.doc.saveAs(path)
    FoamApp.closeDocument(env.doc.Name)
    doc = FoamApp.openDocument(path)
    doc.getObject("PadPart").LengthFwd = 5.0
    doc.getObject("Lens").touch()
    doc.recompute()
    s = doc.getObject("PadPart").Shape
    check(len(s.Solids) == 1 and near(s.Volume, UNION * 5) and doc.getObject("LensMerged").isValid(),
          f"after save/reopen and LengthFwd=5 the pad is one solid of {UNION * 5:.3f} ({s.Volume:.3f})")
    finish("BUG4035")


main()
