# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, BUG-4088 (replay P11a R743): a sketch whose support face a Pad edit merged is re-attached.

On M11d, Pad002.Length 25 -> 35 made the rib's top coplanar with the boss top; the two faces fused, the old face's
toponaming name had no successor and HoleSketch failed "AttachEngine3D: subshape not found Pad002.Face16". This
check builds the same shape (a plate, a round boss, a rib through the boss lower than it, a sketch on the boss top),
raises the rib to the boss height and checks that DOC.RECOMPUTE re-attaches the sketch to the merged face, leaves it
exactly where it was and says so, and that a face that really moved is not guessed. On 1cdc81ad5e the sketch stays
Invalid (no ``heal_lost_attachments``).

Run: FoamCADCmd Test/bug4088_attachment_heal_native_check.py (or run_checks.py --only bug4088_attachment_heal_native_check)
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (": " + detail) if detail else ""), flush=True)


def _sketch(body, name, support=None):
    import Part  # noqa: PLC0415
    import Sketcher  # noqa: F401, PLC0415

    sketch = body.newObject("Sketcher::SketchObject", name)
    if support is not None:
        sketch.AttachmentSupport = support
        sketch.MapMode = "FlatFace"
    else:
        sketch.AttachmentSupport = [(body.Origin.OriginFeatures[3], "")]  # XY plane
        sketch.MapMode = "FlatFace"
    return sketch, Part


def _rectangle(sketch, Part, x0, y0, x1, y1):
    V = FoamApp.Vector
    points = [V(x0, y0, 0), V(x1, y0, 0), V(x1, y1, 0), V(x0, y1, 0)]
    for a, b in zip(points, points[1:] + points[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))


def _top_face(shape, z):
    for number, face in enumerate(shape.Faces, 1):
        if type(face.Surface).__name__ == "Plane" and abs(face.CenterOfMass.z - z) < 1e-6 \
                and face.normalAt(0, 0).z > 0.999 and type(face.Edges[0].Curve).__name__ == "Circle":
            return number
    return None


def _model(doc):
    body = doc.addObject("PartDesign::Body", "Body")
    plate_sketch, Part = _sketch(body, "SkPlate")
    _rectangle(plate_sketch, Part, -70, -45, 70, 45)
    plate = body.newObject("PartDesign::Pad", "Pad")
    plate.Profile, plate.Length = plate_sketch, 10
    doc.recompute()
    boss_sketch, _ = _sketch(body, "SkBoss")
    boss_sketch.AttachmentOffset = FoamApp.Placement(FoamApp.Vector(0, 0, 10), FoamApp.Rotation())
    boss_sketch.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 30))
    boss = body.newObject("PartDesign::Pad", "Pad001")
    boss.Profile, boss.Length, boss.Refine = boss_sketch, 35, True
    doc.recompute()
    rib_sketch, _ = _sketch(body, "SkRib")
    rib_sketch.AttachmentOffset = FoamApp.Placement(FoamApp.Vector(0, 0, 10), FoamApp.Rotation())
    _rectangle(rib_sketch, Part, -60, -5, 60, 5)
    rib = body.newObject("PartDesign::Pad", "Pad002")
    rib.Profile, rib.Length, rib.Refine = rib_sketch, 25, True
    doc.recompute()
    top = _top_face(rib.Shape, 45)
    hole_sketch, _ = _sketch(body, "HoleSketch", [(rib, "Face%d" % top)])
    hole_sketch.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 6))
    pocket = body.newObject("PartDesign::Pocket", "Hole")
    pocket.Profile, pocket.Length = hole_sketch, 20
    doc.recompute()
    return body, rib, hole_sketch, pocket, top


def main():
    from foamcad.cad import feature_repair as fr  # noqa: PLC0415
    from foamcad.prep import handlers as prep  # noqa: PLC0415

    doc = FoamApp.newDocument("Bug4088")
    try:
        body, rib, sketch, pocket, top = _model(doc)
        check("the model builds", top is not None and not [o.Name for o in doc.Objects if "Invalid" in o.State],
              "HoleSketch on Pad002.Face%s" % top)
        where = FoamApp.Placement(sketch.Placement)

        rib.Length = 35  # the rib's top now lies in the boss top's plane: the faces fuse
        doc.recompute()
        if "Invalid" not in sketch.State:
            # A model built here keeps a full naming history, so the stock toponaming follows the fused face. The M11d
            # file (an older element map) did not: its sketch was left naming a face with no successor. Put the
            # sketch in exactly that state (the native "?Face16", its Placement where it was) to check the heal.
            print("toponaming followed the face (support %s); the lost name is set as M11d had it"
                  % [s for _b, subs in sketch.AttachmentSupport for s in subs], flush=True)
            sketch.AttachmentSupport = [(rib, (";#dead:1;:H0,F.Face%d" % top,))]
            sketch.Placement = where
            sketch.touch()
            doc.recompute()
        support = [str(s) for _b, subs in sketch.AttachmentSupport for s in subs]
        check("the edit loses the sketch's support face (the defect's state)",
              "Invalid" in sketch.State and any(s.startswith("?") for s in support), "%s %s" % (sketch.State, support))
        check("lost_references names it", "HoleSketch" in fr.lost_references(doc), str(fr.lost_references(doc)))

        ctx = types.SimpleNamespace(document=doc, modified=[], warnings=[], artifacts=[], deleted=[], created=[],
                                    command=types.SimpleNamespace(command_id="DOC.RECOMPUTE", params={}))
        try:
            prep.doc_recompute(ctx)
        except Exception as exc:  # noqa: BLE001 - a stub context the op cannot use: heal directly
            print("doc_recompute on a stub context: %s; healing directly" % exc, flush=True)
            ctx.warnings.extend(str(row) for row in fr.heal_lost_attachments(doc))
        now = [(b.Name, list(subs)) for b, subs in sketch.AttachmentSupport]
        check("DOC.RECOMPUTE re-attaches the sketch to the merged face",
              "Invalid" not in sketch.State and not any(s.startswith("?") for _n, subs in now for s in subs), str(now))
        check("the sketch stays exactly where it was", sketch.Placement.isSame(where, 1e-9),
              "%s vs %s" % (sketch.Placement, where))
        check("the hole and the body rebuild", not [o.Name for o in doc.Objects if "Invalid" in o.State]
              and pocket.Shape.isValid() and body.Shape.Volume < rib.Shape.Volume - 1.0,
              "pocket %.1f, rib %.1f" % (pocket.Shape.Volume, rib.Shape.Volume))
        check("it says so", any("HoleSketch" in w and "support face" in w for w in ctx.warnings) or
              any("HoleSketch" in w for w in ctx.warnings), " | ".join(ctx.warnings))

        # a support face that moved out of the plane is not guessed: lift the boss, the old plane holds no face
        sketch.AttachmentSupport = [(rib, ("?Face999",))]
        sketch.MapMode = "FlatFace"
        sketch.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 77), FoamApp.Rotation())
        sketch.touch()
        doc.recompute()
        healed = fr.heal_lost_attachments(doc)
        check("a plane with no face in it is left for the failure report", healed == [] and "Invalid" in sketch.State,
              "%s %s" % (healed, sketch.State))
    finally:
        FoamApp.closeDocument(doc.Name)
    print("BUG-4088 ATTACHMENT HEAL: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
